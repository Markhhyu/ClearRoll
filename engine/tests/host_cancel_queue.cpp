#include "cancel_queue.hpp"

#include <iostream>
#include <stdexcept>
#include <string>

namespace {

void require(bool ok, const char* msg) {
    if (!ok) throw std::runtime_error(msg);
}

}  // namespace

int main() {
    try {
        spkhost::BoundedCancelSet set(1024);
        require(set.capacity() == 1024, "default capacity should be 1024");
        require(set.size() == 0, "new set should be empty");

        // Insert 1100 distinct entries; oldest 76 must evict in FIFO order,
        // newest 1024 must all survive (never bulk-cleared at 256).
        for (int i = 0; i < 1100; ++i) {
            const bool inserted = set.insert({"s1", "p" + std::to_string(i)});
            require(inserted, "fresh key should insert");
        }
        require(set.size() == 1024, "size must remain capped at 1024");
        for (int i = 0; i < 76; ++i) {
            require(!set.contains({"s1", "p" + std::to_string(i)}), "oldest entries should have evicted");
        }
        for (int i = 76; i < 1100; ++i) {
            require(set.contains({"s1", "p" + std::to_string(i)}), "recent entries must remain present");
        }

        // Duplicate insert must not evict an existing item.
        require(!set.insert({"s1", "p1099"}), "duplicate insert should return false");
        require(set.size() == 1024, "duplicate insert must not change size");
        require(set.contains({"s1", "p76"}), "duplicate insert must not evict oldest");

        // Erase frees a slot and prevents future false matches.
        require(set.erase({"s1", "p500"}), "erase existing key");
        require(!set.erase({"s1", "p500"}), "second erase returns false");
        require(!set.contains({"s1", "p500"}), "erased key must not be present");
        require(set.size() == 1023, "size decrements after erase");

        require(set.insert({"s2", "fresh"}), "insert into freed slot");
        require(set.size() == 1024, "size returns to 1024");
        require(set.contains({"s1", "p76"}), "oldest survives when a slot was freed");

        std::cout << "BoundedCancelSet tests passed\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "BoundedCancelSet test failed: " << e.what() << "\n";
        return 1;
    }
}
