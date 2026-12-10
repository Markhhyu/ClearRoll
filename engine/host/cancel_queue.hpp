#pragma once
// cancel_queue.hpp -- bounded FIFO set for pending (session, progress_id)
// cancellations. Evicts only the oldest entry at capacity instead of clearing
// the entire table, so recent cancellations survive bursts of stale ones.

#include <cstddef>
#include <deque>
#include <set>
#include <string>
#include <utility>

namespace spkhost {

class BoundedCancelSet {
public:
    using Key = std::pair<std::string, std::string>;

    explicit BoundedCancelSet(std::size_t capacity = 1024) : capacity_(capacity > 0 ? capacity : 1) {}

    bool insert(const Key& key) {
        if (entries_.count(key) > 0) return false;
        while (entries_.size() >= capacity_ && !order_.empty()) {
            const Key oldest = std::move(order_.front());
            order_.pop_front();
            entries_.erase(oldest);
        }
        entries_.insert(key);
        order_.push_back(key);
        return true;
    }

    bool erase(const Key& key) {
        if (entries_.erase(key) == 0) return false;
        for (auto it = order_.begin(); it != order_.end(); ++it) {
            if (*it == key) {
                order_.erase(it);
                break;
            }
        }
        return true;
    }

    bool contains(const Key& key) const {
        return entries_.count(key) > 0;
    }

    std::size_t size() const { return entries_.size(); }
    std::size_t capacity() const { return capacity_; }

private:
    std::size_t capacity_;
    std::set<Key> entries_;
    std::deque<Key> order_;
};

}  // namespace spkhost
