//! The meeting: audio goes to the engine only between Start meeting and End meeting, and only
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

/// What the audio path does.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum AudioMode {
    /// Microphone closed.
    Off,
    /// Microphone open for the settings meter, calibration and the input test; nothing is sent.
    Monitor,
    /// A meeting with a ready engine: audio goes to the engine on this port.
    Send(u16),
}

/// The microphone sends to the engine only in a meeting with a ready engine; otherwise it is open
/// only while the settings window asks to monitor it.
pub fn audio_mode(meeting_active: bool, engine_port: Option<u16>, monitor: bool) -> AudioMode {
    match (meeting_active, engine_port) {
        (true, Some(port)) => AudioMode::Send(port),
        _ if monitor => AudioMode::Monitor,
        _ => AudioMode::Off,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn audio_mode_meeting_wins_over_monitor() {
        assert_eq!(audio_mode(false, Some(5000), false), AudioMode::Off); // before Start meeting: closed
        assert_eq!(audio_mode(true, None, false), AudioMode::Off);        // engine still loading or restarting
        assert_eq!(audio_mode(true, Some(5000), false), AudioMode::Send(5000));
        assert_eq!(audio_mode(true, Some(5000), true), AudioMode::Send(5000));
        assert_eq!(audio_mode(true, None, true), AudioMode::Monitor);     // settings meter keeps running
        assert_eq!(audio_mode(false, Some(5000), true), AudioMode::Monitor); // meter only, nothing sent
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
