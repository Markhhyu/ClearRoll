//! Control for a single install. Cancellation and commit compete for the same
//! atomic state, so a late click cannot undo a committed install or report
//! cancellation once filesystem changes are becoming visible.

use std::collections::HashMap;
use std::sync::{atomic::{AtomicU8, Ordering}, Arc, Mutex, OnceLock};

use serde::Serialize;
use tokio::sync::Notify;

pub const INSTALL_CANCELLED: &str = "pack_install_cancelled";
const RUNNING: u8 = 0;
const CANCELLED: u8 = 1;
const COMMITTING: u8 = 2;
const FINISHED: u8 = 3;
const MAX_JOBS: usize = 4;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ProgressStage {
    Reading,
    FetchingIndex,
    Downloading,
    Verifying,
    Staging,
    Committing,
}

#[derive(Clone, Copy, Serialize)]
pub struct InstallProgress {
    pub stage: ProgressStage,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub completed: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub total: Option<u64>,
    pub cancellable: bool,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum CancelStatus { Accepted, TooLate, NotFound }

type Reporter = Box<dyn Fn(InstallProgress) + Send + Sync>;
type Jobs = Mutex<HashMap<String, Arc<InstallControl>>>;

fn jobs() -> &'static Jobs {
    static JOBS: OnceLock<Jobs> = OnceLock::new();
    JOBS.get_or_init(|| Mutex::new(HashMap::new()))
}

#[derive(Default)]
pub struct InstallControl {
    phase: AtomicU8,
    notify: Notify,
    reporter: OnceLock<Reporter>,
}

impl InstallControl {
    pub fn set_reporter(&self, reporter: impl Fn(InstallProgress) + Send + Sync + 'static) {
        let _ = self.reporter.set(Box::new(reporter));
    }

    pub fn cancel(&self) -> CancelStatus {
        match self.phase.compare_exchange(RUNNING, CANCELLED, Ordering::AcqRel, Ordering::Acquire) {
            Ok(_) => {
                self.notify.notify_one();
                CancelStatus::Accepted
            }
            Err(CANCELLED) => CancelStatus::Accepted,
            Err(_) => CancelStatus::TooLate,
        }
    }

    pub fn check(&self) -> Result<(), String> {
        if self.phase.load(Ordering::Acquire) == CANCELLED { Err(INSTALL_CANCELLED.into()) } else { Ok(()) }
    }

    pub async fn cancelled(&self) {
        loop {
            if self.check().is_err() { return; }
            self.notify.notified().await;
        }
    }

    fn report(&self, stage: ProgressStage, completed: Option<u64>, total: Option<u64>) {
        if let Some(send) = self.reporter.get() {
            send(InstallProgress { stage, completed, total, cancellable: self.phase.load(Ordering::Acquire) == RUNNING });
        }
    }

    pub fn progress(&self, stage: ProgressStage, completed: Option<u64>, total: Option<u64>) -> Result<(), String> {
        self.check()?;
        self.report(stage, completed, total);
        self.check()
    }

    /// The last cancellable instruction. After a successful CAS, no
    /// cancellation check may replace the actual commit outcome.
    pub fn begin_commit(&self) -> Result<(), String> {
        self.phase.compare_exchange(RUNNING, COMMITTING, Ordering::AcqRel, Ordering::Acquire)
            .map_err(|_| INSTALL_CANCELLED.to_string())?;
        self.report(ProgressStage::Committing, None, None);
        Ok(())
    }

    pub fn finish<T>(&self, result: Result<T, String>) -> Result<T, String> {
        if self.phase.swap(FINISHED, Ordering::AcqRel) == CANCELLED { Err(INSTALL_CANCELLED.into()) } else { result }
    }
}

/// Owned by the command until the worker finishes (success, error or
/// cancellation). Registration comes before the first progress notification.
pub struct InstallJob {
    id: Option<String>,
    pub control: Arc<InstallControl>,
}

impl InstallJob {
    pub fn register(id: Option<String>) -> Result<Self, String> {
        let control = Arc::new(InstallControl::default());
        if let Some(id) = &id {
            if !(8..=64).contains(&id.len()) || !id.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_')) {
                return Err("invalid pack install operation id".into());
            }
            let mut active = jobs().lock().map_err(|_| "pack install registry is unavailable")?;
            if active.len() >= MAX_JOBS || active.contains_key(id) {
                return Err("another pack install has this id or the job limit was reached".into());
            }
            active.insert(id.clone(), Arc::clone(&control));
        }
        Ok(Self { id, control })
    }
}

impl Drop for InstallJob {
    fn drop(&mut self) {
        if let Some(id) = &self.id {
            if let Ok(mut active) = jobs().lock() { active.remove(id); }
        }
    }
}

pub fn cancel_install(id: &str) -> Result<CancelStatus, String> {
    let active = jobs().lock().map_err(|_| "pack install registry is unavailable")?;
    Ok(active.get(id).map_or(CancelStatus::NotFound, |job| job.cancel()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn cancellation_uses_the_registered_job_and_wakes_a_waiting_download() {
        let id = "await-install-1";
        let job = InstallJob::register(Some(id.into())).unwrap();
        assert!(InstallJob::register(Some(id.into())).is_err());
        let control = Arc::clone(&job.control);
        let waiting = tokio::spawn(async move { control.cancelled().await });
        assert_eq!(cancel_install(id).unwrap(), CancelStatus::Accepted);
        tokio::time::timeout(std::time::Duration::from_secs(1), waiting).await.unwrap().unwrap();
        assert_eq!(job.control.finish(Ok(1)).unwrap_err(), INSTALL_CANCELLED);
        assert_eq!(cancel_install(id).unwrap(), CancelStatus::TooLate);
        drop(job);
        assert_eq!(cancel_install(id).unwrap(), CancelStatus::NotFound);
    }
}
