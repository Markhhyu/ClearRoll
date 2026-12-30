#pragma once

#include <QPointer>
#include <QQuickWindow>
#include <QSGTexture>
#include <QtCore/qt_windows.h>
#include <rhi/qrhi.h>

#include <atomic>
#include <cstdint>

namespace {
struct Step {
    int seq = 0;
    int slot = 0;
    bool check = false;
};

enum class Poll { Wait, Next, Quit, Error };

// Open with delete sharing so the controller can replace step.txt atomically.
Poll readStep(const QString &path, Step &current)
{
    const HANDLE file = CreateFileW(reinterpret_cast<LPCWSTR>(path.utf16()), GENERIC_READ,
                                    FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                    nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE)
        return GetLastError() == ERROR_FILE_NOT_FOUND ? Poll::Wait : Poll::Error;
    char buffer[32];
    DWORD count = 0;
    const BOOL ok = ReadFile(file, buffer, sizeof(buffer), &count, nullptr);
    CloseHandle(file);
    if (!ok || count == 0 || count == sizeof(buffer))
        return Poll::Error;
    const auto fields = QByteArray(buffer, count).trimmed().split(' ');
    if (fields.size() != 3)
        return Poll::Error;
    const int seq = fields[0].toInt();
    const int slot = fields[1].toInt();
    const int check = fields[2].toInt();
    if (fields[0] != QByteArray::number(seq) || fields[1] != QByteArray::number(slot) ||
        fields[2] != QByteArray::number(check) || slot < 0 || slot >= 3 || check < 0 || check > 1)
        return Poll::Error;
    if (seq == 255 && !slot && !check)
        return Poll::Quit;
    if (seq < 1 || seq > 240)
        return Poll::Error;
    if (seq == current.seq)
        return slot == current.slot && check == current.check ? Poll::Wait : Poll::Error;
    if (seq != current.seq + 1)
        return Poll::Error;
    current = {seq, slot, check == 1};
    return Poll::Next;
}

// The controller owns every lease. The canvas neither claims nor releases slots.
class Stream {
    static constexpr size_t header = 64;
    static constexpr size_t stride = 144 * 1024 * 1024;
    const uchar *base = nullptr;
    QPointer<QSGTexture> texture;

public:
    Step step; // written by the GUI only after the preceding receipt
    std::atomic<int> completed{-1};
    std::atomic<int> uploads{0};

    bool open(const QString &name)
    {
        const HANDLE mapping = OpenFileMappingW(FILE_MAP_READ, FALSE,
                                                reinterpret_cast<LPCWSTR>(name.utf16()));
        if (!mapping)
            return false;
        base = static_cast<const uchar *>(MapViewOfFile(mapping, FILE_MAP_READ, 0, 0,
                                                       header + 3 * stride));
        CloseHandle(mapping);
        return base != nullptr;
    }

    ~Stream()
    {
        if (base)
            UnmapViewOfFile(base);
    }

    bool leased() const
    {
        // Windows x64. Aligned, lock-free acquire, no interlocked write to a read-only view.
        using State = std::atomic_ref<const std::uint32_t>;
        static_assert(State::is_always_lock_free && State::required_alignment <= 4);
        if (!base || step.slot < 0 || step.slot >= 3)
            return false;
        const auto *p = reinterpret_cast<const std::uint32_t *>(base + 16 + 4 * step.slot);
        return State(*p).load(std::memory_order_acquire) == 3;
    }

    QSGTexture *create(QQuickWindow *window, QSize size)
    {
        if (texture || !window->rhi())
            return nullptr;
        auto *gpu = window->rhi()->newTexture(QRhiTexture::RGBA8, size);
        if (gpu->create())
            texture = window->createTextureFromRhiTexture(gpu);
        if (!texture)
            delete gpu;
        return texture;
    }

    // Only the render thread touches the scene graph texture. No CPU image or
    // shared-memory pointer is cached in the scene graph. Grab redraws reuse it.
    bool update(QQuickWindow &window, int seq, int bytes)
    {
        if (seq <= uploads.load())
            return true;
        if (seq != uploads.load() + 1 || step.seq != seq || !leased() ||
            !texture || !texture->rhiTexture() || !window.swapChain())
            return false;
        auto *cmd = window.swapChain()->currentFrameCommandBuffer();
        if (!cmd)
            return false;
        const auto *data = base + header + stride * step.slot;
        const QByteArray source = QByteArray::fromRawData(reinterpret_cast<const char *>(data), bytes);
        QRhiTextureSubresourceUploadDescription src(source);
        auto *batch = window.rhi()->nextResourceUpdateBatch();
        batch->uploadTexture(texture->rhiTexture(),
                             QRhiTextureUploadDescription(QRhiTextureUploadEntry(0, 0, src)));
        cmd->resourceUpdate(batch);
        ++uploads;
        return true;
    }
};
}
