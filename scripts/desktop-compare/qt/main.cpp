#include <QDir>
#include <QFile>
#include <QGuiApplication>
#include <QQuickImageProvider>
#include <QQuickItem>
#include <QQuickView>
#include <QTemporaryFile>
#include <QThread>
#include <QTimer>
#include <QtCore/qt_windows.h>
#include <rhi/qrhi.h>

#include <atomic>

namespace {
constexpr QSize inputSize(1920, 1280);
constexpr int inputBytes = inputSize.width() * inputSize.height() * 4;
std::atomic<int> textures{0};

// The provider and all factories share one immutable, top-down CPU image.
// Each factory requests a new full-size texture, without an atlas or mipmaps.
class Factory final : public QQuickTextureFactory {
public:
    explicit Factory(const QImage &image) : image_(image) {}
    QSize textureSize() const override { return image_.size(); }
    int textureByteCount() const override { return inputBytes; }
    QSGTexture *createTexture(QQuickWindow *window) const override
    {
        auto *texture = window->createTextureFromImage(image_);
        if (texture)
            ++textures;
        return texture;
    }
private:
    QImage image_;
};

class Provider final : public QQuickImageProvider {
public:
    explicit Provider(const QImage &image) : QQuickImageProvider(Texture), image_(image) {}
    QQuickTextureFactory *requestTexture(const QString &, QSize *size, const QSize &) override
    {
        if (size)
            *size = image_.size();
        return new Factory(image_);
    }
private:
    QImage image_;
};

// Same-directory rename, without a durability flush on the measurement path.
// A reader on Windows may briefly deny delete sharing during replacement.
bool publish(const QString &target, QByteArrayView bytes)
{
    QString src;
    {
        QTemporaryFile temp(target + ".XXXXXX");
        if (!temp.open() || temp.write(bytes.data(), bytes.size()) != bytes.size() || !temp.flush())
            return false;
        src = QDir::toNativeSeparators(temp.fileName());
        temp.setAutoRemove(false);
    }
    const QString dst = QDir::toNativeSeparators(target);
    for (int attempt = 0; attempt < 10; ++attempt) {
        if (MoveFileExW(reinterpret_cast<LPCWSTR>(src.utf16()),
                        reinterpret_cast<LPCWSTR>(dst.utf16()), MOVEFILE_REPLACE_EXISTING))
            return true;
        const auto error = GetLastError();
        if (error != ERROR_SHARING_VIOLATION && error != ERROR_ACCESS_DENIED)
            break;
        QThread::msleep(1);
    }
    QFile::remove(src);
    return false;
}

// Render-thread state. The GUI thread is blocked during synchronization.
// grabWindow() can repaint the same step, so only acknowledge each change once.
struct Completion {
    int synced = -1;
    int rendered = -1;
    int last = -1;
    std::atomic<bool> capturing{false};
    std::atomic<int> finishes{0};

    void connectWindow(QQuickView &view, const QDir &run)
    {
        QObject::connect(&view, &QQuickWindow::afterSynchronizing, &view, [this, &view] {
            synced = view.rootObject()->property("frameNumber").toInt();
        }, Qt::DirectConnection);
        QObject::connect(&view, &QQuickWindow::afterRendering, &view, [this] {
            rendered = synced;
        }, Qt::DirectConnection);
        QObject::connect(&view, &QQuickWindow::afterFrameEnd, &view, [this, &view, run] {
            const int n = rendered;
            rendered = -1;
            if (n < 0 || n == last)
                return;
            last = n;
            auto *rhi = view.rhi();
            if (!rhi || rhi->backend() != QRhi::Vulkan || rhi->isRecordingFrame() ||
                rhi->finish() != QRhi::FrameOpSuccess || rhi->isDeviceLost()) {
                qCritical() << "Qt GPU completion failed at" << n;
                QMetaObject::invokeMethod(&view, [] { QCoreApplication::exit(7); }, Qt::QueuedConnection);
                return;
            }
            ++finishes;
            const bool capture = n == 0 || n == 1 || n == 4 || n == 52;
            capturing.store(capture);
            if (!publish(run.filePath("done.txt"), QByteArray::number(n))) {
                qCritical() << "Qt marker publication failed at" << n;
                QMetaObject::invokeMethod(&view, [] { QCoreApplication::exit(8); }, Qt::QueuedConnection);
                return;
            }
            if (capture) {
                QMetaObject::invokeMethod(&view, [this, &view, run, n] {
                    const QImage rgba = view.grabWindow().convertToFormat(QImage::Format_RGBA8888);
                    const QString path = run.filePath(QString("pixels-%1.rgba").arg(n));
                    if (rgba.size() != QSize(960, 640) || rgba.bytesPerLine() != 960 * 4 ||
                        !publish(path, QByteArrayView(rgba.constBits(), rgba.sizeInBytes()))) {
                        qCritical() << "Qt window readback failed at" << n;
                        QCoreApplication::exit(9);
                        return;
                    }
                    capturing.store(false);
                }, Qt::QueuedConnection);
            }
        }, Qt::DirectConnection);
    }
};
}

int main(int argc, char **argv)
{
    qputenv("QT_FORCE_STDERR_LOGGING", "1");
    qputenv("QT_ENABLE_HIGHDPI_SCALING", "0");
    qputenv("QT_SCALE_FACTOR", "1");
    qputenv("QSG_INFO", "1");
    qputenv("QSG_RHI_BACKEND", "vulkan");
    QGuiApplication app(argc, argv);
    if (app.arguments().size() != 2)
        return 2;
    const QDir run(app.arguments().at(1));
    const bool upload = run.exists("upload.flag");
    QFile file(run.filePath("input.rgba"));
    QImage image(inputSize, QImage::Format_RGBA8888_Premultiplied);
    if (image.isNull() || !file.open(QIODevice::ReadOnly) || file.size() != inputBytes ||
        file.read(reinterpret_cast<char *>(image.bits()), inputBytes) != inputBytes) {
        qCritical("Expected a 1920x1280 opaque RGBA8 input");
        return 3;
    }
    file.close();

    const bool fence = run.exists("fence.flag");
    Completion completion;
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Vulkan);
    QQuickView view;
    view.setTitle("CRBench-qt");
    view.setFlags(Qt::Window | Qt::FramelessWindowHint | Qt::WindowStaysOnTopHint);
    view.setColor(Qt::black);
    view.setGeometry(80, 100, 960, 640);
    view.engine()->addImageProvider("bench", new Provider(image));
    view.setInitialProperties({{"upload", upload}});
    view.setSource(QUrl("qrc:/Canvas.qml"));
    if (view.status() != QQuickView::Ready || view.devicePixelRatio() != 1) {
        qCritical() << view.errors() << "DPR" << view.devicePixelRatio();
        return 4;
    }
    QObject::connect(&view, &QQuickWindow::sceneGraphInitialized, &view, [&] {
        auto *rhi = view.rhi();
        if (!rhi || rhi->backend() != QRhi::Vulkan) {
            qCritical("Vulkan RHI unavailable");
            QMetaObject::invokeMethod(&app, [] { QCoreApplication::exit(5); }, Qt::QueuedConnection);
            return;
        }
        const auto info = rhi->driverInfo();
        qInfo() << "Qt" << qVersion() << "Vulkan" << info << "upload" << upload;
        if (info.deviceType == QRhiDriverInfo::CpuDevice)
            QMetaObject::invokeMethod(&app, [] { QCoreApplication::exit(5); }, Qt::QueuedConnection);
    }, Qt::DirectConnection);
    if (fence)
        completion.connectWindow(view, run);
    view.show();

    int current = 0;
    int updates = 0;
    QTimer poll;
    poll.setTimerType(Qt::PreciseTimer);
    const QString stepFile = run.filePath("step.txt");
    QObject::connect(&poll, &QTimer::timeout, &view, [&] {
        if (fence && completion.capturing.load())
            return;
        QFile step(stepFile);
        if (!step.open(QIODevice::ReadOnly))
            return;
        const QByteArray bytes = step.read(16);
        step.close();
        bool ok = false;
        const int n = bytes.trimmed().toInt(&ok);
        if (!ok || bytes.size() == 16 || n == current || n < 0 || n > 255)
            return;
        if (n == 255) {
            app.quit();
            return;
        }
        current = n;
        ++updates;
        view.rootObject()->setProperty("frameNumber", n);
    });
    poll.start(1);
    QTimer::singleShot(45000, Qt::PreciseTimer, &app, [] { QCoreApplication::exit(6); });
    const int result = app.exec();
    if (fence)
        qInfo() << "QRhi::finish successes" << completion.finishes.load();
    qInfo() << "updates" << updates << "textures" << textures.load();
    return result;
}
