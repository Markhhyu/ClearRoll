"""RAW-02B. Image-only admission. Never use these batches for timing."""
import math
import time

from resource_watch import Stop, Watch


class QualityWatch(Watch):
    idle_cpu_limit = None
    drained = False

    def _record(self, stage, flags, **fields):
        if self.stopped:
            raise Stop("closed")
        return super()._record(stage, flags, campaign_kind="quality_only",
                               timing_claims_allowed=False, **fields)

    def admit(self, budget_mib, *, exclusive, clear):
        rows = super().admit(budget_mib, exclusive=exclusive, clear=clear)
        self.idle_peak = max(r["vram_used_mib"] for r in rows)
        if self.ceiling + math.ceil(.05 * self.total) >= math.floor(self.total * self.limit / 100):
            self._record("idle", ["headroom"])
        return rows

    def drain(self, empty):
        """Require fresh observations after exit. A busy sample resets the streak."""
        if not self.followed or self.drained or self.stopped:
            self._record("drain", ["sequence"])
        start = self.clock()
        consecutive = 0
        while self.clock() - start < 5:
            time.sleep(.1)
            row = self.tick("drain")
            ready = empty() is True and row["vram_used_mib"] <= self.idle_peak + 128
            consecutive = consecutive + 1 if ready else 0
            if consecutive == 2 and self.clock() - start < 5:
                self.drained = True
                return
        self._record("drain", ["residual"])

    def finish(self, empty):
        if not self.drained or empty() is not True:
            self._record("drain", ["incomplete"])
        self.ceiling = min(self.ceiling, self.idle_peak + 128)
        super().finish()
