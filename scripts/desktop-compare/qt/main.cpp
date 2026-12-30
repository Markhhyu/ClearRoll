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
#include <condition_variable>
#include <cstdlib>
#include <thread>
#include "stream.h"

namespace {
constexpr QSize inputSize(1920, 1280);
constexpr int inputBytes = inputSize.width() * inputSize.height() * 4;
std::atomic<int> textures{0};

// The file benchmark shares an immutable image across factories. Stream mode
// uses one full-size GPU texture and updates it before each new render pass.
class Factory final : public QQuickTextureFactory {
public:
    Factory(const QImage &image, Stream *stream) : image_(image), stream_(stream) {}
    QSize textureSize() const override { return inputSize; }
    int textureByteCount() const override { return inputBytes; }
    QSGTexture *createTexture(QQuickWindow *window) const override
    {
        auto *texture = stream_ ? stream_->create(window, inputSize) : window->createTextureFromImage(image_);
        if (texture)
            ++textures;
        return texture;
    }
private:
    QImage image_;
    Stream *stream_;
};

class Provider final : public QQuickImageProvider {
public:
    Provider(const QImage &image, Stream *stream)
        : QQuickImageProvider(Texture), image_(image), stream_(stream) {}
    QQuickTextureFactory *requestTexture(const QString &, QSize *size, const QSize &) override
    {
        if (size)
            *size = inputSize;
        return new Factory(image_, stream_);
    }
private:
    QImage image_;
    Stream *stream_;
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

    void connectWindow(QQuickView &view, const QDir &run, Stream *stream)
    {
        QObject::connect(&view, &QQuickWindow::afterSynchronizing, &view, [this, &view] {
            synced = view.rootObject()->property("frameNumber").toInt();
        }, Qt::DirectConnection);
        if (stream) {
            QObject::connect(&view, &QQuickWindow::beforeRendering, &view, [this, &view, stream] {
                if (!stream->update(view, synced, inputBytes)) {
                    qCritical() << "Qt stream upload rejected at" << synced;
                    QMetaObject::invokeMethod(&view, [] { QCoreApplication::exit(11); }, Qt::QueuedConnection);
                }
            }, Qt::DirectConnection);
        }
        QObject::connect(&view, &QQuickWindow::afterRendering, &view, [this] {
            rendered = synced;
        }, Qt::DirectConnection);
        QObject::connect(&view, &QQuickWindow::afterFrameEnd, &view, [this, &view, run, stream] {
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
            if (stream && (textures.load() != 1 || stream->uploads.load() != n ||
                           stream->step.seq != n || (n > 0 && !stream->leased()))) {
                qCritical() << "Qt stream frame or lease mismatch at" << n;
                QMetaObject::invokeMethod(&view, [] { QCoreApplication::exit(12); }, Qt::QueuedConnection);
                return;
            }
            ++finishes;
            const bool capture = stream ? stream->step.check : (n == 0 || n == 1 || n == 4 || n == 52);
            capturing.store(capture);
            if (!publish(run.filePath("done.txt"), QByteArray::number(n))) {
                qCritical() << "Qt marker publication failed at" << n;
                QMetaObject::invokeMethod(&view, [] { QCoreApplication::exit(8); }, Qt::QueuedConnection);
                return;
            }
            if (capture) {
                QMetaObject::invokeMethod(&view, [this, &view, run, n, stream] {
                    const QImage rgba = view.grabWindow().convertToFormat(QImage::Format_RGBA8888);
                    const QString path = run.filePath(QString("pixels-%1.rgba").arg(n));
                    if ((stream && !stream->leased()) ||
                        rgba.size() != QSize(960, 640) || rgba.bytesPerLine() != 960 * 4 ||
                        !publish(path, QByteArrayView(rgba.constBits(), rgba.sizeInBytes()))) {
                        qCritical() << "Qt window readback failed at" << n;
                        QCoreApplication::exit(9);
                        return;
                    }
                    capturing.store(false);
                    if (stream)
                        stream->completed.store(n);
                }, Qt::QueuedConnection);
            } else if (stream) {
                stream->completed.store(n);
            }
        }, Qt::DirectConnection);
    }
};
}

int main(int argc, char **argv)
{
    const QString mapping = qEnvironmentVariable("CR_STREAM_MAP");
    // A GUI timer alone cannot interrupt a stalled graphics driver.
    std::jthread watchdog;
    if (!mapping.isEmpty()) {
        watchdog = std::jthread([](std::stop_token stop) {
            std::mutex mutex;
            std::unique_lock lock(mutex);
            std::condition_variable_any cv;
            cv.wait_for(lock, stop, std::chrono::seconds(240), [] { return false; });
            if (!stop.stop_requested())
                std::_Exit(6);
        });
    }
    qputenv("QT_FORCE_STDERR_LOGGING", "1");
    qputenv("QT_ENABLE_HIGHDPI_SCALING", "0");
    qputenv("QT_SCALE_FACTOR", "1");
    qputenv("QSG_INFO", "1");
    qputenv("QSG_RHI_BACKEND", "vulkan");
    QGuiApplication app(argc, argv);
    if (app.arguments().size() != 2)
        return 2;
    const QDir run(app.arguments().at(1));
    Stream shared;
    Stream *stream = mapping.isEmpty() ? nullptr : &shared;
    const bool upload = !stream && run.exists("upload.flag");
    QImage image;
    if (stream) {
        if (!run.isAbsolute() || !stream->open(mapping)) {
            qCritical("Qt stream mapping unavailable");
            return 10;
        }
    } else {
        QFile file(run.filePath("input.rgba"));
        image = QImage(inputSize, QImage::Format_RGBA8888_Premultiplied);
        if (image.isNull() || !file.open(QIODevice::ReadOnly) || file.size() != inputBytes ||
            file.read(reinterpret_cast<char *>(image.bits()), inputBytes) != inputBytes) {
            qCritical("Expected a 1920x1280 opaque RGBA8 input");
            return 3;
        }
    }

    const bool fence = stream || run.exists("fence.flag");
    Completion completion;
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Vulkan);
    QQuickView view;
    view.setTitle("CRBench-qt");
    view.setFlags(Qt::Window | Qt::FramelessWindowHint | Qt::WindowStaysOnTopHint);
    view.setColor(Qt::black);
    view.setGeometry(80, 100, 960, 640);
    view.engine()->addImageProvider("bench", new Provider(image, stream));
    view.setInitialProperties({{"upload", upload}, {"stream", stream != nullptr}});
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
        completion.connectWindow(view, run, stream);
    view.show();

    int current = 0;
    int updates = 0;
    QTimer poll;
    poll.setTimerType(Qt::PreciseTimer);
    const QString stepFile = QDir::toNativeSeparators(run.filePath("step.txt"));
    QObject::connect(&poll, &QTimer::timeout, &view, [&] {
        if (fence && completion.capturing.load())
            return;
        if (stream) {
            if (stream->completed.load() != stream->step.seq)
                return;
            switch (readStep(stepFile, stream->step)) {
            case Poll::Wait: return;
            case Poll::Quit: app.quit(); return;
            case Poll::Error:
                qCritical() << "Qt stream command rejected after" << stream->step.seq;
                app.exit(13);
                return;
            case Poll::Next:
                view.rootObject()->setProperty("frameNumber", stream->step.seq);
                return;
            }
        }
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
    QTimer::singleShot(stream ? 240000 : 45000, Qt::PreciseTimer, &app, [] { QCoreApplication::exit(6); });
    const int result = app.exec();
    if (fence)
        qInfo() << "QRhi::finish successes" << completion.finishes.load();
    if (stream)
        qInfo("STREAM frames=%d uploads=%d", qMax(0, stream->completed.load()), stream->uploads.load());
    else
        qInfo() << "updates" << updates << "textures" << textures.load();
    return result;
}
