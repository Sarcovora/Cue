//! The meeting: the microphone is open only between Start meeting and End meeting, and only
//! while the engine is ready to listen.

use serde::Serialize;

#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize)]
pub struct Meeting {
    pub active: bool,
    pub muted: bool,
}

impl Meeting {
    /// Start meeting: a fresh start is never muted.
    pub fn start(&mut self) {
        self.active = true;
        self.muted = false;
    }

    pub fn end(&mut self) {
        self.active = false;
        self.muted = false;
    }
}

/// The engine port to capture for, or None if the microphone should be closed.
pub fn capture_port(meeting_active: bool, engine_port: Option<u16>) -> Option<u16> {
    if meeting_active { engine_port } else { None }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mic_opens_only_in_a_meeting_with_a_ready_engine() {
        assert_eq!(capture_port(false, Some(5000)), None); // before Start meeting: closed
        assert_eq!(capture_port(true, None), None);        // engine still loading or restarting
        assert_eq!(capture_port(true, Some(5000)), Some(5000));
    }

    #[test]
    fn starting_unmutes_and_ending_keeps_nothing_running() {
        let mut m = Meeting::default();
        assert!(!m.active && !m.muted);
        m.muted = true;
        m.start();
        assert!(m.active && !m.muted);
        m.end();
        assert!(!m.active && !m.muted);
    }
}
