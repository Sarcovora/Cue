//! Starts the Python engine (docs/protocol.md), waits for its ready line, restarts it once if it
//! dies, and kills it when the app goes away.

use serde::Serialize;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

const READY_PREFIX: &str = "CUE_ENGINE_READY ";
/// Restart after an exit unless the engine already stopped this many times within RESTART_WINDOW:
/// a crash in a long meeting is restarted again, a crash loop is not.
const MAX_EXITS: usize = 2;
const RESTART_WINDOW: Duration = Duration::from_secs(300);

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "lowercase")]
pub enum EngineState {
    Starting,
    Ready { port: u16 },
    Exited { code: Option<i32> },
    Failed { reason: String },
}

/// What the engine demands, next to the ordinary token, before it frees the model's memory. Only
/// the shell and the engine know it: the windows have the ordinary token, so they (or a page that
/// got hold of it) cannot ask for this. A type of its own, printed as `QuitToken(..)` and not
/// serializable, so it cannot slip into a log line or an event.
#[derive(Clone, PartialEq)]
pub struct QuitToken(String);

impl QuitToken {
    pub fn new() -> QuitToken {
        QuitToken(new_token())
    }

    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl std::fmt::Debug for QuitToken {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("QuitToken(..)")
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct EngineCommand {
    pub program: PathBuf,
    pub args: Vec<String>,
    pub cwd: PathBuf,
    /// Written to the engine's stdin as the first line (the token, docs/protocol.md).
    pub stdin_line: Option<String>,
    /// Written to the engine's stdin as the second line (with_quit_token).
    pub quit_token: Option<QuitToken>,
}

impl EngineCommand {
    /// The engine from the repository's virtual environment. `CUE_ENGINE_CMD` (split on
    /// whitespace) replaces the program and its leading arguments.
    /// The engine picks its own port (`--port 0`) and gets the token on stdin, never in argv.
    pub fn dev(repo_root: &Path, token: &str) -> EngineCommand {
        let tail: Vec<String> = ["-m", "cue.server", "--asr", "pcm", "--watch-parent", "--token-stdin", "--host", "127.0.0.1", "--port", "0"]
            .into_iter()
            .map(String::from)
            .collect();
        let (program, mut args) = match std::env::var("CUE_ENGINE_CMD") {
            Ok(cmd) if !cmd.trim().is_empty() => {
                let mut parts = cmd.split_whitespace().map(String::from);
                let program = PathBuf::from(parts.next().unwrap());
                (program, parts.collect::<Vec<_>>())
            }
            _ => {
                let venv = if cfg!(windows) { ".venv\\Scripts\\python.exe" } else { ".venv/bin/python" };
                (repo_root.join(venv), Vec::new())
            }
        };
        args.extend(tail);
        EngineCommand { program, args, cwd: repo_root.to_path_buf(), stdin_line: Some(token.to_string()), quit_token: None }
    }

    /// Let the engine accept the request to free the model's memory (quit_cleanup.rs): the token
    /// goes on stdin after the ordinary one, never in argv.
    pub fn with_quit_token(mut self, token: &QuitToken) -> EngineCommand {
        self.args.push("--quit-token-stdin".to_string());
        self.quit_token = Some(token.clone());
        self
    }

    /// Start with the translation model chosen in Settings; empty leaves it to the engine.
    pub fn with_model(mut self, model: &str) -> EngineCommand {
        if !model.is_empty() {
            self.args.extend(["--model".to_string(), model.to_string()]);
        }
        self
    }
}

pub fn parse_ready_line(line: &str) -> Option<u16> {
    let json = line.trim().strip_prefix(READY_PREFIX)?;
    let v: serde_json::Value = serde_json::from_str(json).ok()?;
    u16::try_from(v.get("port")?.as_u64()?).ok()
}

/// Whether to start the engine again after an exit, given the times of its earlier exits.
pub fn restart_allowed(exits: &[Instant], now: Instant) -> bool {
    exits.iter().filter(|t| now.duration_since(**t) < RESTART_WINDOW).count() < MAX_EXITS
}

/// A port nobody listens on, for tests (the engine picks its own port now).
#[cfg(test)]
pub fn free_port() -> u16 {
    std::net::TcpListener::bind(("127.0.0.1", 0))
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(0)
}

pub fn new_token() -> String {
    let bytes: [u8; 16] = rand::random();
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

pub struct EngineSupervisor {
    stop: Arc<AtomicBool>,
    child: Arc<Mutex<Option<Child>>>,
    thread: Option<JoinHandle<()>>,
}

impl EngineSupervisor {
    /// `make_cmd` builds the command for each (re)start; the engine reports its own port.
    pub fn start(
        make_cmd: impl Fn() -> EngineCommand + Send + 'static,
        ready_timeout: Duration,
        on_state: impl Fn(EngineState) + Send + 'static,
    ) -> EngineSupervisor {
        let stop = Arc::new(AtomicBool::new(false));
        let child: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
        let (stop2, child2) = (stop.clone(), child.clone());
        let thread = std::thread::spawn(move || run(make_cmd, ready_timeout, on_state, stop2, child2));
        EngineSupervisor { stop, child, thread: Some(thread) }
    }
}

impl Drop for EngineSupervisor {
    /// Kills the engine. There is a short window between spawning the engine and storing it in
    /// `child` in which a drop cannot see it; `--watch-parent` covers that case (the engine exits
    /// when this app's end of its stdin closes), so keep that flag on every launch.
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(mut c) = self.child.lock().unwrap().take() {
            let _ = c.kill();
            let _ = c.wait();
        }
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

fn run(
    make_cmd: impl Fn() -> EngineCommand,
    ready_timeout: Duration,
    on_state: impl Fn(EngineState),
    stop: Arc<AtomicBool>,
    slot: Arc<Mutex<Option<Child>>>,
) {
    let mut exits: Vec<Instant> = Vec::new();
    loop {
        if stop.load(Ordering::SeqCst) {
            return;
        }
        on_state(EngineState::Starting);
        let cmd = make_cmd();
        let mut command = Command::new(&cmd.program);
        command
            .args(&cmd.args)
            .current_dir(&cmd.cwd)
            // held open for the engine's whole life: when this app ends, even by crashing, the
            // pipe closes and an engine started with --watch-parent exits (docs/protocol.md)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());
        #[cfg(windows)]
        prepare_windows(&mut command);
        let mut child = match command.spawn() {
            Ok(c) => c,
            Err(e) => {
                on_state(EngineState::Failed { reason: spawn_error(&cmd.program, &e) });
                return;
            }
        };
        // the token, then the quit token: the engine reads them in this order
        let lines = [cmd.stdin_line.as_deref(), cmd.quit_token.as_ref().map(QuitToken::expose)];
        let input: String = lines.into_iter().flatten().map(|line| format!("{line}\n")).collect();
        if let Some(stdin) = child.stdin.as_mut() {
            use std::io::Write;
            let _ = stdin.write_all(input.as_bytes()).and_then(|_| stdin.flush());
        }
        // Stdout is read on its own thread for the whole life of the process, so the pipe never
        // fills up; only the ready line matters.
        let (tx, rx) = mpsc::channel::<u16>();
        let stdout = child.stdout.take().unwrap();
        std::thread::spawn(move || {
            // bytes, not lines(): that stops at the first line that is not UTF-8
            let (mut out, mut bytes) = (BufReader::new(stdout), Vec::new());
            while matches!(out.read_until(b'\n', &mut bytes), Ok(n) if n > 0) {
                let text = String::from_utf8_lossy(&bytes);
                let line = text.trim_end();
                match parse_ready_line(line) {
                    Some(port) => {
                        let _ = tx.send(port);
                    }
                    None => eprintln!("{line}"), // engine logs
                }
                bytes.clear();
            }
        });
        *slot.lock().unwrap() = Some(child);

        let deadline = Instant::now() + ready_timeout;
        let ready = loop {
            if stop.load(Ordering::SeqCst) {
                return;
            }
            match rx.recv_timeout(Duration::from_millis(100)) {
                Ok(port) => break Some(port),
                Err(_) if Instant::now() >= deadline => break None,
                Err(_) => {
                    if exited(&slot).is_some() {
                        break None;
                    }
                }
            }
        };
        let code = match ready {
            Some(port) => {
                on_state(EngineState::Ready { port });
                loop {
                    if stop.load(Ordering::SeqCst) {
                        return;
                    }
                    if let Some(code) = exited(&slot) {
                        break code;
                    }
                    std::thread::sleep(Duration::from_millis(100));
                }
            }
            None => match exited(&slot) {
                Some(code) => code,
                None => {
                    kill(&slot);
                    on_state(EngineState::Failed {
                        reason: format!("The engine did not become ready in {} s.", ready_timeout.as_secs()),
                    });
                    return;
                }
            },
        };
        on_state(EngineState::Exited { code });
        let now = Instant::now();
        exits.push(now);
        if !restart_allowed(&exits, now) {
            on_state(EngineState::Failed {
                reason: format!("The engine stopped {MAX_EXITS} times in {} minutes.", RESTART_WINDOW.as_secs() / 60),
            });
            return;
        }
    }
}

/// What Windows needs for a Python child whose output goes into a pipe.
#[cfg(windows)]
fn prepare_windows(command: &mut Command) {
    // UTF-8 instead of the system code page, in which printing Chinese raises an error
    command.env("PYTHONUTF8", "1");
    if !cfg!(debug_assertions) {
        // A release build has no console: without this flag the engine opens one of its own. It also
        // has no stderr to inherit, and Python code (uvicorn) fails when sys.stderr is None.
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW).stderr(Stdio::null());
    }
}

fn spawn_error(program: &Path, e: &std::io::Error) -> String {
    if e.kind() == std::io::ErrorKind::NotFound && program.is_absolute() {
        return format!(
            "The engine could not start: {} was not found. Set up the Python environment first (see README.md).",
            program.display()
        );
    }
    format!("The engine could not start: {e}")
}

/// Some(exit code) once the child has exited (and clears the slot); None while it runs.
fn exited(slot: &Arc<Mutex<Option<Child>>>) -> Option<Option<i32>> {
    let mut guard = slot.lock().unwrap();
    let status = guard.as_mut()?.try_wait().ok()??;
    *guard = None;
    Some(status.code())
}

fn kill(slot: &Arc<Mutex<Option<Child>>>) {
    if let Some(mut c) = slot.lock().unwrap().take() {
        let _ = c.kill();
        let _ = c.wait();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Arc, Mutex};
    use std::time::{Duration, Instant};

    fn python() -> &'static str {
        if cfg!(windows) { "python" } else { "python3" }
    }

    /// A fake engine, launched like the real one: it reads the token line from stdin (and writes
    /// it to `token.txt`), binds its own port and has `port` set for the body.
    fn fake(dir: &Path, body: &str) -> impl Fn() -> EngineCommand + Send + 'static {
        let script = dir.join("fake_engine.py");
        std::fs::write(&script, format!(
            "import sys, time, os, json, socket\n\
             open(os.path.join(os.path.dirname(__file__), 'token.txt'), 'w').write(sys.stdin.readline().strip())\n\
             sock = socket.create_server(('127.0.0.1', 0)); port = sock.getsockname()[1]\n{body}\n")).unwrap();
        let cwd = dir.to_path_buf();
        move || EngineCommand {
            program: python().into(),
            args: vec![script.to_string_lossy().into()],
            cwd: cwd.clone(),
            stdin_line: Some("tok".into()),
            quit_token: None,
        }
    }

    const READY: &str = "print('CUE_ENGINE_READY ' + json.dumps({'port': port, 'version': '0.1.0'}), flush=True)";

    fn collect() -> (Arc<Mutex<Vec<EngineState>>>, impl Fn(EngineState) + Send + 'static) {
        let seen = Arc::new(Mutex::new(Vec::new()));
        let s = seen.clone();
        (seen, move |st| s.lock().unwrap().push(st))
    }

    fn wait_until(seen: &Arc<Mutex<Vec<EngineState>>>, secs: u64, pred: impl Fn(&[EngineState]) -> bool) -> Vec<EngineState> {
        let end = Instant::now() + Duration::from_secs(secs);
        loop {
            let v = seen.lock().unwrap().clone();
            if pred(&v) || Instant::now() > end {
                return v;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    fn is_ready(s: &EngineState) -> bool {
        matches!(s, EngineState::Ready { .. })
    }

    #[test]
    fn restart_budget_allows_spaced_crashes() {
        let now = Instant::now();
        assert!(restart_allowed(&[], now));
        assert!(restart_allowed(&[now - Duration::from_secs(3600)], now)); // one an hour ago
        assert!(restart_allowed(&[now - Duration::from_secs(3600), now - Duration::from_secs(400)], now));
    }

    #[test]
    fn restart_budget_stops_fast_crash_loops() {
        let now = Instant::now();
        let e = [now - Duration::from_secs(100), now - Duration::from_secs(10)];
        assert!(!restart_allowed(&e, now)); // 2 exits within 5 minutes: stop
    }

    #[test]
    fn chosen_model_is_passed_only_when_there_is_one() {
        let c = EngineCommand::dev(Path::new("/repo"), "tok");
        assert_eq!(c.clone().with_model(""), c);
        assert!(c.with_model("gemma4:26b").args.ends_with(&["--model".to_string(), "gemma4:26b".to_string()]));
    }

    #[test]
    fn token_goes_to_stdin_not_argv() {
        let c = EngineCommand::dev(Path::new("/repo"), "tok");
        assert!(!c.args.iter().any(|a| a == "tok"), "{:?}", c.args);
        assert!(c.args.iter().any(|a| a == "--token-stdin"));
        assert_eq!(c.stdin_line.as_deref(), Some("tok"));
        let dir = tempfile::tempdir().unwrap();
        let (seen, on) = collect();
        let _sup = EngineSupervisor::start(fake(dir.path(), &format!("{READY}\ntime.sleep(30)")), Duration::from_secs(10), on);
        wait_until(&seen, 10, |v| v.iter().any(is_ready));
        assert_eq!(std::fs::read_to_string(dir.path().join("token.txt")).unwrap(), "tok");
    }

    #[test]
    fn quit_token_is_announced_in_argv_but_only_ever_sent_on_stdin() {
        let quit = QuitToken::new();
        let plain = EngineCommand::dev(Path::new("/repo"), "tok");
        assert!(!plain.args.iter().any(|a| a == "--quit-token-stdin")); // dev alone: as before
        let c = plain.with_quit_token(&quit);
        for flag in ["--watch-parent", "--token-stdin", "--quit-token-stdin"] {
            assert_eq!(c.args.iter().filter(|a| *a == flag).count(), 1, "{flag}: {:?}", c.args);
        }
        assert!(!c.args.iter().any(|a| a.contains(quit.expose())));
        assert!(!format!("{c:?}").contains(quit.expose()), "the quit token is printed with the command");
    }

    #[test]
    fn the_engine_reads_the_token_and_then_the_quit_token_at_every_start() {
        let dir = tempfile::tempdir().unwrap();
        let quit = QuitToken::new();
        // each run adds a line with what it read after the first line, then crashes
        let log = dir.path().join("second.txt");
        let body = format!(
            "import threading\n\
             threading.Thread(target=lambda: open({:?}, 'a', newline='').write(sys.stdin.readline()), daemon=True).start()\n\
             {READY}\ntime.sleep(0.5)\nos._exit(3)",
            log.to_string_lossy());
        let make = fake(dir.path(), &body);
        let (q, (seen, on)) = (quit.clone(), collect());
        let _sup = EngineSupervisor::start(move || make().with_quit_token(&q), Duration::from_secs(10), on);
        wait_until(&seen, 15, |v| v.iter().any(|s| matches!(s, EngineState::Failed { .. })));
        assert_eq!(std::fs::read_to_string(dir.path().join("token.txt")).unwrap(), "tok");
        let second = std::fs::read_to_string(&log).unwrap_or_default();
        assert!(second == format!("{0}\n{0}\n", quit.expose()), "expected one quit token per start");
    }

    #[test]
    fn ready_port_comes_from_the_engine() {
        let dir = tempfile::tempdir().unwrap();
        let portfile = dir.path().join("port");
        let (seen, on) = collect();
        let body = format!("open({:?}, 'w').write(str(port))\n{READY}\ntime.sleep(30)", portfile.to_string_lossy());
        let _sup = EngineSupervisor::start(fake(dir.path(), &body), Duration::from_secs(10), on);
        let v = wait_until(&seen, 10, |v| v.iter().any(is_ready));
        let bound: u16 = std::fs::read_to_string(&portfile).unwrap().parse().unwrap();
        assert!(v.contains(&EngineState::Ready { port: bound }), "{v:?}");
    }

    #[test]
    fn parses_ready_line() {
        assert_eq!(parse_ready_line("CUE_ENGINE_READY {\"port\": 51234, \"version\": \"0.1.0\"}"), Some(51234));
        assert_eq!(parse_ready_line("[server] warmed up"), None);
        assert_eq!(parse_ready_line("CUE_ENGINE_READY not-json"), None);
    }

    #[test]
    fn token_is_32_hex_chars_and_random() {
        let (a, b) = (new_token(), new_token());
        assert_eq!(a.len(), 32);
        assert!(a.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(a, b);
    }

    #[test]
    fn reports_ready() {
        let dir = tempfile::tempdir().unwrap();
        let (seen, on) = collect();
        let _sup = EngineSupervisor::start(fake(dir.path(), &format!("{READY}\ntime.sleep(30)")), Duration::from_secs(10), on);
        let v = wait_until(&seen, 10, |v| v.iter().any(is_ready));
        assert_eq!(v[0], EngineState::Starting);
        assert!(matches!(v[1], EngineState::Ready { port } if port > 0));
    }

    #[test]
    fn waits_for_slow_ready_line() {
        let dir = tempfile::tempdir().unwrap();
        let (seen, on) = collect();
        let _sup = EngineSupervisor::start(fake(dir.path(), &format!("time.sleep(2)\n{READY}\ntime.sleep(30)")), Duration::from_secs(10), on);
        let v = wait_until(&seen, 10, |v| v.iter().any(is_ready));
        assert!(v.iter().any(is_ready), "{v:?}");

        let dir2 = tempfile::tempdir().unwrap();
        let (seen2, on2) = collect();
        let _sup2 = EngineSupervisor::start(fake(dir2.path(), "time.sleep(30)"), Duration::from_secs(1), on2);
        let v2 = wait_until(&seen2, 5, |v| v.iter().any(|s| matches!(s, EngineState::Failed { .. })));
        assert_eq!(v2.last(), Some(&EngineState::Failed { reason: "The engine did not become ready in 1 s.".into() }));
    }

    #[test]
    fn supervisor_reports_exit() {
        let dir = tempfile::tempdir().unwrap();
        let (seen, on) = collect();
        let _sup = EngineSupervisor::start(fake(dir.path(), &format!("{READY}\ntime.sleep(0.3)\nsys.exit(3)")), Duration::from_secs(10), on);
        let v = wait_until(&seen, 15, |v| v.iter().any(|s| matches!(s, EngineState::Failed { .. })));
        let kinds: Vec<&str> = v.iter().map(|s| match s {
            EngineState::Starting => "starting",
            EngineState::Ready { .. } => "ready",
            EngineState::Exited { .. } => "exited",
            EngineState::Failed { .. } => "failed",
        }).collect();
        assert_eq!(kinds, ["starting", "ready", "exited", "starting", "ready", "exited", "failed"]);
        assert_eq!(v[2], EngineState::Exited { code: Some(3) });
        assert_eq!(v[6], EngineState::Failed { reason: "The engine stopped 2 times in 5 minutes.".into() });
    }

    #[test]
    fn a_log_line_that_is_not_utf8_does_not_hide_the_ready_line() {
        // a library may write in the system code page; reading must go on
        let dir = tempfile::tempdir().unwrap();
        let (seen, on) = collect();
        let body = format!("sys.stdout.buffer.write(b'caf\\xe9\\r\\n'); sys.stdout.flush()\n{READY}\ntime.sleep(30)");
        let _sup = EngineSupervisor::start(fake(dir.path(), &body), Duration::from_secs(5), on);
        let v = wait_until(&seen, 10, |v| v.iter().any(|s| is_ready(s) || matches!(s, EngineState::Failed { .. })));
        assert!(v.iter().any(is_ready), "{v:?}");
    }

    #[test]
    fn the_engine_can_log_chinese() {
        // on Windows a piped stdout defaults to the system code page, where this print would raise
        let dir = tempfile::tempdir().unwrap();
        let (seen, on) = collect();
        let _sup = EngineSupervisor::start(fake(dir.path(), &format!("print('神的經綸', flush=True)\n{READY}\ntime.sleep(30)")), Duration::from_secs(5), on);
        let v = wait_until(&seen, 10, |v| v.iter().any(|s| is_ready(s) || matches!(s, EngineState::Failed { .. })));
        assert!(v.iter().any(is_ready), "{v:?}");
    }

    #[test]
    fn a_missing_virtual_environment_is_named() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().to_path_buf();
        let program = root.join("no-venv-here").join("python.exe");
        let (seen, on) = collect();
        let p = program.clone();
        let _sup = EngineSupervisor::start(
            move || EngineCommand { program: p.clone(), args: vec![], cwd: root.clone(), stdin_line: None, quit_token: None },
            Duration::from_secs(5), on);
        let v = wait_until(&seen, 5, |v| v.iter().any(|s| matches!(s, EngineState::Failed { .. })));
        let Some(EngineState::Failed { reason }) = v.last() else { panic!("{v:?}") };
        assert!(reason.contains(&*program.to_string_lossy()) && reason.contains("README.md"), "{reason}");
    }

    /// In a virtual environment on Windows, python.exe is a launcher that runs the real Python as
    /// its child. The engine (which holds the port) must be gone after a drop, not only the launcher.
    #[test]
    fn an_engine_in_a_virtual_environment_is_gone_after_drop() {
        let dir = tempfile::tempdir().unwrap();
        let venv = dir.path().join("venv");
        let made = Command::new(python()).args(["-m", "venv", "--without-pip"]).arg(&venv).status().unwrap();
        assert!(made.success());
        let program = venv.join(if cfg!(windows) { "Scripts\\python.exe" } else { "bin/python" });
        // like the real engine's --watch-parent
        let body = format!(
            "import threading\nthreading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()\n{READY}\ntime.sleep(60)");
        let make = fake(dir.path(), &body);
        let (seen, on) = collect();
        let sup = EngineSupervisor::start(move || EngineCommand { program: program.clone(), ..make() }, Duration::from_secs(20), on);
        let v = wait_until(&seen, 25, |v| v.iter().any(is_ready));
        let Some(EngineState::Ready { port }) = v.iter().find(|s| is_ready(s)).cloned() else { panic!("{v:?}") };
        let listening = || std::net::TcpStream::connect(("127.0.0.1", port)).is_ok();
        assert!(listening());
        drop(sup);
        let end = Instant::now() + Duration::from_secs(5);
        while listening() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(50));
        }
        assert!(!listening(), "the engine still holds port {port} after drop");
    }

    #[cfg(unix)]
    #[test]
    fn child_killed_on_drop() {
        let dir = tempfile::tempdir().unwrap();
        let pidfile = dir.path().join("pid");
        let (seen, on) = collect();
        let body = format!("open({:?}, 'w').write(str(os.getpid()))\n{READY}\ntime.sleep(60)", pidfile.to_string_lossy());
        let sup = EngineSupervisor::start(fake(dir.path(), &body), Duration::from_secs(10), on);
        wait_until(&seen, 10, |v| v.iter().any(is_ready));
        let pid = std::fs::read_to_string(&pidfile).unwrap();
        drop(sup);
        let end = Instant::now() + Duration::from_secs(2);
        let alive = || std::process::Command::new("kill").args(["-0", pid.trim()]).status().unwrap().success();
        while alive() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(50));
        }
        assert!(!alive(), "engine process {pid} still running after drop");
    }

    #[test]
    fn dev_command_runs_the_venv_python() {
        let c = EngineCommand::dev(Path::new("/repo"), "tok");
        let venv = if cfg!(windows) { "/repo/.venv\\Scripts\\python.exe" } else { "/repo/.venv/bin/python" };
        if std::env::var("CUE_ENGINE_CMD").is_err() {
            assert_eq!(c.program, PathBuf::from(venv));
        }
        assert!(c.args.ends_with(&["-m", "cue.server", "--asr", "pcm", "--watch-parent", "--token-stdin", "--host", "127.0.0.1", "--port", "0"].map(String::from)));
        assert_eq!(c.cwd, PathBuf::from("/repo"));
    }
}
