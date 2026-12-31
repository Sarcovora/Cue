//! When Cue quits, and only if the operator asked for it in Settings > Display: tell the engine to
//! free the translation model's memory. Best effort, with a hard limit on the time it may take.

use crate::engine::QuitToken;
use std::io::{self, ErrorKind, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::{Duration, Instant};

/// For everything together: connecting, sending and every read of the answer.
const TOTAL: Duration = Duration::from_millis(1500);

/// Far more than the engine's answer needs; anything longer is not our engine.
const MAX_ANSWER: usize = 16 * 1024;

/// What came of it, for the log. Holds no token.
#[derive(Debug)]
pub enum Outcome {
    /// 200: the engine freed the model's memory.
    Freed,
    /// 503: the engine left the model alone.
    Skipped,
    /// Any other status: not an answer to this request that we know.
    Unexpected(u16),
    /// No answer, or none in time.
    Failed(io::Error),
}

/// `engine` is the port and token of a ready engine, None while there is none. Returns None when
/// there was nothing to do. The caller quits either way.
pub fn on_quit(enabled: bool, engine: Option<(u16, &str)>, quit_token: &QuitToken) -> Option<Outcome> {
    let (port, token) = engine.filter(|_| enabled)?;
    Some(match post(port, token, quit_token, Instant::now() + TOTAL) {
        Ok(200) => Outcome::Freed,
        Ok(503) => Outcome::Skipped,
        Ok(status) => Outcome::Unexpected(status),
        Err(e) => Outcome::Failed(e),
    })
}

impl std::fmt::Display for Outcome {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Outcome::Freed => write!(f, "done"),
            Outcome::Skipped => write!(f, "skipped by the engine"),
            Outcome::Unexpected(status) => write!(f, "not done, HTTP {status}"),
            Outcome::Failed(e) => write!(f, "no answer: {e}"),
        }
    }
}

/// Plain HTTP straight to this computer: no proxy, and a redirect is just another status.
fn post(port: u16, token: &str, quit_token: &QuitToken, deadline: Instant) -> io::Result<u16> {
    let mut s = TcpStream::connect_timeout(&SocketAddr::from((Ipv4Addr::LOCALHOST, port)), left(deadline)?)?;
    let request = format!(
        "POST /api/quit-cleanup HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Cue-Token: {token}\r\nX-Cue-Quit-Token: {}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        quit_token.expose()
    );
    s.set_write_timeout(Some(left(deadline)?))?;
    s.write_all(request.as_bytes())?; // small enough for one write into the socket's buffer
    // The engine answers when it has finished, so the end of the headers is all we wait for.
    let (mut answer, mut buf) = (Vec::new(), [0u8; 1024]);
    while !answer.windows(4).any(|w| w == b"\r\n\r\n") {
        if answer.len() > MAX_ANSWER {
            return Err(ErrorKind::InvalidData.into());
        }
        // what is left of the total, set again for every read: slow bytes never add time
        s.set_read_timeout(Some(left(deadline)?))?;
        match s.read(&mut buf) {
            Ok(0) => return Err(ErrorKind::UnexpectedEof.into()),
            Ok(n) => answer.extend_from_slice(&buf[..n]),
            Err(e) if e.kind() == ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
    status(&answer).ok_or_else(|| ErrorKind::InvalidData.into())
}

/// The time left, never zero (which the socket calls refuse).
fn left(deadline: Instant) -> io::Result<Duration> {
    let d = deadline.saturating_duration_since(Instant::now());
    if d.is_zero() { Err(ErrorKind::TimedOut.into()) } else { Ok(d) }
}

/// The number in "HTTP/1.1 200 OK".
fn status(answer: &[u8]) -> Option<u16> {
    let text = String::from_utf8_lossy(answer);
    let mut words = text.lines().next()?.split(' ');
    words.next()?.starts_with("HTTP/1.").then_some(())?;
    words.next()?.parse().ok()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    fn listener() -> (TcpListener, u16) {
        let l = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = l.local_addr().unwrap().port();
        (l, port)
    }

    fn read_request(s: &mut TcpStream) -> String {
        s.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        let (mut got, mut b) = (Vec::new(), [0u8; 1]);
        while !got.ends_with(b"\r\n\r\n") && matches!(s.read(&mut b), Ok(1)) {
            got.push(b[0]);
        }
        String::from_utf8(got).unwrap()
    }

    /// Whether anybody has connected (connections wait in the listener's queue).
    fn was_called(l: &TcpListener) -> bool {
        l.set_nonblocking(true).unwrap();
        l.accept().is_ok()
    }

    #[test]
    fn posts_to_the_engine_and_waits_for_its_answer() {
        let (l, port) = listener();
        let server = thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            let req = read_request(&mut s);
            thread::sleep(Duration::from_millis(300)); // the engine is unloading the model
            s.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok").unwrap();
            req
        });
        let quit = QuitToken::new();
        let t = Instant::now();
        let outcome = on_quit(true, Some((port, "synthetic-token")), &quit);
        let took = t.elapsed();
        assert!(matches!(outcome, Some(Outcome::Freed)), "{outcome:?}");
        assert!(took >= Duration::from_millis(300), "did not wait for the answer: {took:?}");
        let req = server.join().unwrap();
        let mut lines = req.split("\r\n");
        assert_eq!(lines.next(), Some("POST /api/quit-cleanup HTTP/1.1"));
        let headers: Vec<&str> = lines.collect();
        for want in ["X-Cue-Token: synthetic-token", "Content-Length: 0", "Connection: close"] {
            assert!(headers.contains(&want), "{want} missing");
        }
        assert!(headers.contains(&format!("Host: 127.0.0.1:{port}").as_str()));
        assert!(headers.contains(&format!("X-Cue-Quit-Token: {}", quit.expose()).as_str()), "quit token missing");
    }

    #[test]
    fn a_skipped_cleanup_or_a_refusal_is_not_reported_as_freed() {
        let ask = |answer: &'static str| {
            let (l, port) = listener();
            let server = thread::spawn(move || {
                let (mut s, _) = l.accept().unwrap();
                read_request(&mut s);
                s.write_all(format!("HTTP/1.1 {answer}\r\nContent-Length: 0\r\n\r\n").as_bytes()).unwrap();
            });
            let outcome = on_quit(true, Some((port, "synthetic-token")), &QuitToken::new());
            server.join().unwrap();
            outcome
        };
        let skipped = ask("503 Service Unavailable");
        assert!(matches!(skipped, Some(Outcome::Skipped)), "{skipped:?}");
        let refused = ask("403 Forbidden");
        assert!(matches!(refused, Some(Outcome::Unexpected(403))), "{refused:?}");
    }

    #[test]
    fn only_when_switched_on_and_the_engine_is_ready() {
        let (l, port) = listener();
        let quit = QuitToken::new();
        assert!(on_quit(false, Some((port, "synthetic-token")), &quit).is_none());
        assert!(on_quit(true, None, &quit).is_none());
        assert!(!was_called(&l));
        // the same listener does see a request when both hold (it never answers)
        assert!(on_quit(true, Some((port, "synthetic-token")), &quit).is_some());
        assert!(was_called(&l));
    }

    fn assert_gave_up_in_time(took: Duration) {
        assert!(took >= Duration::from_millis(1400), "gave up early: {took:?}");
        assert!(took < Duration::from_millis(2200), "held up quitting: {took:?}");
    }

    #[test]
    fn a_silent_engine_cannot_hold_up_quitting() {
        let (_l, port) = listener(); // accepts in its queue, never answers
        let t = Instant::now();
        assert!(matches!(on_quit(true, Some((port, "synthetic-token")), &QuitToken::new()), Some(Outcome::Failed(_))));
        assert_gave_up_in_time(t.elapsed());
    }

    #[test]
    fn a_trickling_answer_does_not_extend_the_deadline() {
        // each read succeeds well within any per-read timeout; only a total deadline ends this
        let (l, port) = listener();
        let server = thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            read_request(&mut s);
            let _ = s.write_all(b"HTTP/1.1 200 OK\r\nX-Slow: ");
            for _ in 0..40 {
                if s.write_all(b"a").is_err() {
                    break;
                }
                thread::sleep(Duration::from_millis(100));
            }
        });
        let t = Instant::now();
        assert!(matches!(on_quit(true, Some((port, "synthetic-token")), &QuitToken::new()), Some(Outcome::Failed(_))));
        assert_gave_up_in_time(t.elapsed());
        server.join().unwrap();
    }

    #[test]
    fn a_redirect_is_not_followed() {
        let (l, port) = listener();
        let (elsewhere, other) = listener();
        let server = thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            read_request(&mut s);
            let answer = format!("HTTP/1.1 307 Temporary Redirect\r\nLocation: http://127.0.0.1:{other}/\r\nContent-Length: 0\r\n\r\n");
            s.write_all(answer.as_bytes()).unwrap();
        });
        let outcome = on_quit(true, Some((port, "synthetic-token")), &QuitToken::new());
        assert!(matches!(outcome, Some(Outcome::Unexpected(307))), "{outcome:?}");
        server.join().unwrap();
        assert!(!was_called(&elsewhere));
    }

    #[test]
    fn an_engine_that_is_gone_or_talks_nonsense_is_only_an_error() {
        let (l, port) = listener();
        drop(l);
        assert!(matches!(on_quit(true, Some((port, "synthetic-token")), &QuitToken::new()), Some(Outcome::Failed(_))));

        let (l, port) = listener();
        let server = thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            read_request(&mut s);
            s.write_all(b"\xff\xfe nonsense\r\n\r\n").unwrap();
        });
        assert!(matches!(on_quit(true, Some((port, "synthetic-token")), &QuitToken::new()), Some(Outcome::Failed(_))));
        server.join().unwrap();
    }
}
