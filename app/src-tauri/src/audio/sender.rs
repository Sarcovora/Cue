//! Streams 16 kHz audio to the engine's /audio WebSocket (docs/protocol.md).

use std::net::{SocketAddr, TcpStream};
use std::time::Duration;
use tungstenite::{Message, WebSocket};

/// Never let a frozen engine block the audio thread for long: quitting the app and changing the
/// input both wait for that thread.
const CONNECT_TIMEOUT: Duration = Duration::from_secs(1);
const IO_TIMEOUT: Duration = Duration::from_millis(500);

/// 20 ms at 16 kHz: the unit sent to the engine. Small, so framing adds at most 20 ms of lag
/// (measured end to end in the shell: 222 ms with 100 ms frames, 133 ms with 20 ms frames).
pub const FRAME: usize = 320;

pub struct PcmSender {
    url: String,
    addr: SocketAddr,
    ws: Option<WebSocket<TcpStream>>,
    buf: Vec<f32>,
}

impl PcmSender {
    pub fn connect(port: u16, token: &str) -> anyhow::Result<PcmSender> {
        let mut s = PcmSender::lazy(port, token);
        s.reconnect()?;
        Ok(s)
    }

    /// A sender that connects on first use (the engine may not be listening yet).
    pub fn lazy(port: u16, token: &str) -> PcmSender {
        PcmSender {
            url: format!("ws://127.0.0.1:{port}/audio?token={token}"),
            addr: SocketAddr::from(([127, 0, 0, 1], port)),
            ws: None,
            buf: Vec::new(),
        }
    }

    fn reconnect(&mut self) -> anyhow::Result<()> {
        let stream = TcpStream::connect_timeout(&self.addr, CONNECT_TIMEOUT)?;
        stream.set_read_timeout(Some(IO_TIMEOUT))?;
        stream.set_write_timeout(Some(IO_TIMEOUT))?;
        stream.set_nodelay(true)?; // small frames, send at once
        let (ws, _) = tungstenite::client(self.url.as_str(), stream).map_err(|e| anyhow::anyhow!("{e}"))?;
        self.ws = Some(ws);
        Ok(())
    }

    /// Sends whole 20 ms frames as soon as they are complete; keeps the remainder. After an
    /// error the connection is dropped and re-made on the next call; audio from a failed send is
    /// lost rather than delayed.
    pub fn send(&mut self, samples_16k: &[f32]) -> anyhow::Result<()> {
        self.buf.extend_from_slice(samples_16k);
        if self.buf.len() < FRAME {
            return Ok(());
        }
        if self.ws.is_none() {
            if let Err(e) = self.reconnect() {
                self.buf.clear();
                return Err(e);
            }
        }
        let ws = self.ws.as_mut().unwrap();
        let whole = self.buf.len() / FRAME * FRAME;
        for frame in self.buf[..whole].chunks_exact(FRAME) {
            let bytes: Vec<u8> = frame.iter().flat_map(|v| v.to_le_bytes()).collect();
            if let Err(e) = ws.send(Message::Binary(bytes.into())) {
                self.ws = None;
                self.buf.clear();
                return Err(e.into());
            }
        }
        self.buf.drain(..whole);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::sync::mpsc;

    /// A stand-in engine: accepts one connection, checks the token, collects binary messages.
    fn fake_engine(token: &'static str) -> (u16, mpsc::Receiver<Vec<u8>>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let check = |req: &tungstenite::handshake::server::Request, resp| {
                assert_eq!(req.uri().path(), "/audio");
                assert_eq!(req.uri().query(), Some(format!("token={token}").as_str()));
                Ok(resp)
            };
            let mut ws = tungstenite::accept_hdr(stream, check).unwrap();
            while let Ok(msg) = ws.read() {
                if let tungstenite::Message::Binary(b) = msg {
                    tx.send(b.to_vec()).unwrap();
                }
            }
        });
        (port, rx)
    }

    #[test]
    fn gives_up_quickly_on_a_frozen_engine() {
        // Review finding: an engine that accepts the connection but never answers must not hang
        // the audio thread (which quitting the app and changing the input both wait for).
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            let _held = listener.accept().unwrap();      // accept, then say nothing
            std::thread::sleep(std::time::Duration::from_secs(10));
        });
        let t = std::time::Instant::now();
        assert!(PcmSender::connect(port, "t").is_err());
        assert!(t.elapsed() < std::time::Duration::from_secs(2), "took {:?}", t.elapsed());
    }

    #[test]
    fn sender_frames_are_contiguous_f32le() {
        let (port, rx) = fake_engine("t0k");
        let mut s = PcmSender::connect(port, "t0k").unwrap();
        let ramp: Vec<f32> = (0..800).map(|i| i as f32).collect();
        s.send(&ramp[..140]).unwrap();
        s.send(&ramp[140..400]).unwrap();
        s.send(&ramp[400..]).unwrap();
        let a = rx.recv_timeout(std::time::Duration::from_secs(2)).unwrap();
        let b = rx.recv_timeout(std::time::Duration::from_secs(2)).unwrap();
        assert_eq!((a.len(), b.len()), (FRAME * 4, FRAME * 4));
        let got: Vec<f32> = a.iter().chain(b.iter()).copied().collect::<Vec<u8>>()
            .chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect();
        assert_eq!(got, (0..640).map(|i| i as f32).collect::<Vec<_>>());
        assert!(rx.recv_timeout(std::time::Duration::from_millis(200)).is_err()); // 160 still buffered
    }
}
