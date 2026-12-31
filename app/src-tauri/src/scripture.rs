//! The optional offline scripture database (Traditional Chinese), read only, for the scripture
//! panel. It is installed by hand on an approved computer, in one fixed folder:
//!
//!   <app config dir>/scripture-zh-Hant/manifest.json
//!   <app config dir>/scripture-zh-Hant/chapters/<book>/<chapter>.json
//!
//! The text is private: errors are fixed codes that never quote a file, nothing here is logged, and
//! the types that hold text have no Debug, so they cannot be printed by accident.

use serde::{Deserialize, Serialize};
use std::io::Read;
use std::path::Path;

/// The folder in the app's config directory. Never taken from a window or a setting.
pub const DIR: &str = "scripture-zh-Hant";

/// What went wrong, as the code the window receives. Never carries text or a path.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum Problem {
    /// Offline scripture is not turned on in Settings.
    Off,
    NotInstalled,
    InvalidDatabase,
    BadReference,
    MissingChapter,
    InvalidChapter,
}

/// What Settings shows about the database: counts only.
#[derive(Debug, PartialEq, Serialize)]
pub struct Summary {
    pub verses: u64,
    pub notes: u64,
}

#[derive(Serialize, Deserialize)]
pub struct Verse {
    pub verse: u32,
    pub text: String,
    pub notes: Vec<String>,
}

#[derive(Serialize, Deserialize)]
pub struct Chapter {
    pub book: u32,
    pub chapter: u32,
    #[serde(default, deserialize_with = "read_heading", skip_serializing_if = "Option::is_none")]
    pub heading: Option<String>,
    /// Notes on a psalm's heading, which stands before verse 1. Only Psalms has them; left out
    /// when there are none.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub heading_notes: Vec<String>,
    pub verses: Vec<Verse>,
}

// Missing is allowed, but an explicit null is not a string.
fn read_heading<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    String::deserialize(d).map(Some)
}

#[derive(Deserialize)]
struct Manifest {
    schema: u32,
    language: String,
    complete: bool,
    books: u32,
    chapters: u64,
    verses: u64,
    notes: u64,
}

const BOOKS: u32 = 66;
const PSALMS: u32 = 19;
const CHAPTERS: u64 = 1189;
/// Psalms has the most chapters, Psalm 119 the most verses.
const MAX_CHAPTER_NO: u32 = 150;
const MAX_VERSE_NO: u32 = 176;
const MAX_MANIFEST: u64 = 64 * 1024;
/// Chapters are at most a few hundred kilobytes with notes; anything over this is not one.
const MAX_CHAPTER: u64 = 4 * 1024 * 1024;

#[derive(PartialEq)]
enum Found {
    Nothing,
    Dir,
    File,
    /// A link, a device, or something that cannot be looked at: never opened.
    Other,
}

/// What is at this path itself, without following a link.
fn look(path: &Path) -> Found {
    match std::fs::symlink_metadata(path) {
        Ok(m) if m.is_dir() => Found::Dir,
        Ok(m) if m.is_file() => Found::File,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Found::Nothing,
        _ => Found::Other,
    }
}

/// The reason for a failure is dropped on purpose: serde's messages quote the file.
fn read_json<T: serde::de::DeserializeOwned>(path: &Path, max: u64) -> Option<T> {
    let mut bytes = Vec::new();
    std::fs::File::open(path).ok()?.take(max + 1).read_to_end(&mut bytes).ok()?;
    if bytes.len() as u64 > max {
        return None;
    }
    serde_json::from_slice(&bytes).ok()
}

/// Checks the database's manifest. Reads no scripture text.
pub fn summary(root: &Path) -> Result<Summary, Problem> {
    match look(root) {
        Found::Nothing => return Err(Problem::NotInstalled),
        Found::Dir => {}
        _ => return Err(Problem::InvalidDatabase),
    }
    let path = root.join("manifest.json");
    if look(&path) != Found::File {
        return Err(Problem::InvalidDatabase);
    }
    let m: Manifest = read_json(&path, MAX_MANIFEST).ok_or(Problem::InvalidDatabase)?;
    let valid = m.schema == 1
        && m.language == "zh-Hant"
        && m.complete
        && m.books == BOOKS
        && m.chapters == CHAPTERS
        && m.verses >= CHAPTERS;
    if !valid {
        return Err(Problem::InvalidDatabase);
    }
    Ok(Summary { verses: m.verses, notes: m.notes })
}

/// One chapter. `enabled` is the interpreter's own setting: without it no text leaves the disk.
/// The path is built from two checked numbers, so a window can never name a file.
pub fn read_chapter(root: &Path, enabled: bool, book: u32, chapter: u32) -> Result<Chapter, Problem> {
    if !enabled {
        return Err(Problem::Off);
    }
    if !(1..=BOOKS).contains(&book) || !(1..=MAX_CHAPTER_NO).contains(&chapter) {
        return Err(Problem::BadReference);
    }
    summary(root)?;
    let chapters = root.join("chapters");
    let folder = chapters.join(book.to_string());
    let file = folder.join(format!("{chapter}.json"));
    for (path, want) in [(&chapters, Found::Dir), (&folder, Found::Dir), (&file, Found::File)] {
        match look(path) {
            Found::Nothing => return Err(Problem::MissingChapter),
            found if found == want => {}
            _ => return Err(Problem::InvalidChapter),
        }
    }
    let c: Chapter = read_json(&file, MAX_CHAPTER).ok_or(Problem::InvalidChapter)?;
    let ascending = c.verses.windows(2).all(|v| v[0].verse < v[1].verse);
    let in_range = c.verses.iter().all(|v| (1..=MAX_VERSE_NO).contains(&v.verse));
    if c.verses.iter().any(|v| v.text.trim().is_empty() || v.notes.iter().any(|n| n.trim().is_empty())) {
        return Err(Problem::InvalidChapter);
    }
    let heading_ok = c.heading.iter().chain(&c.heading_notes)
        .all(|text| book == PSALMS && !text.trim().is_empty());
    if (c.book, c.chapter) != (book, chapter) || c.verses.is_empty() || !ascending || !in_range || !heading_ok {
        return Err(Problem::InvalidChapter);
    }
    Ok(c)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};
    use std::path::PathBuf;

    // All text here is made up for the tests.
    fn manifest() -> Value {
        json!({"schema": 1, "language": "zh-Hant", "complete": true, "books": 66, "chapters": 1189,
               "verses": 31000, "notes": 12})
    }

    fn chapter(book: u32, chapter: u32) -> Value {
        json!({"book": book, "chapter": chapter, "verses": [
            {"verse": 1, "text": "測試甲", "notes": []},
            {"verse": 2, "text": "測試乙", "notes": ["註解一", "註解二"]}]})
    }

    #[test]
    fn rejects_blank_verse_or_ordinary_note() {
        let (dir, root) = database();
        let _keep_alive = dir;
        let mut blank = chapter(45, 8);
        blank["verses"][0]["text"] = json!("　\n");
        let mut note = chapter(45, 8);
        note["verses"][1]["notes"][0] = json!("  ");
        for damaged in [blank, note] {
            write(&root, "chapters/45/8.json", &damaged);
            assert!(matches!(read_chapter(&root, true, 45, 8), Err(Problem::InvalidChapter)));
        }
    }

    /// A database with one chapter, 45/8.
    fn database() -> (tempfile::TempDir, PathBuf) {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join(DIR);
        std::fs::create_dir_all(root.join("chapters/45")).unwrap();
        write(&root, "manifest.json", &manifest());
        write(&root, "chapters/45/8.json", &chapter(45, 8));
        (dir, root)
    }

    fn write(root: &Path, file: &str, v: &Value) {
        std::fs::write(root.join(file), v.to_string()).unwrap();
    }

    fn problem(root: &Path, book: u32, chapter: u32) -> Option<Problem> {
        read_chapter(root, true, book, chapter).err()
    }

    #[test]
    fn reads_a_whole_chapter_with_its_notes() {
        let (_d, root) = database();
        let c = read_chapter(&root, true, 45, 8).ok().expect("a valid chapter");
        // what the window receives
        assert_eq!(serde_json::to_value(&c).unwrap(), chapter(45, 8));
        assert_eq!(summary(&root), Ok(Summary { verses: 31000, notes: 12 }));
    }

    #[test]
    fn no_text_is_given_out_unless_turned_on() {
        let (_d, root) = database();
        assert_eq!(read_chapter(&root, false, 45, 8).err(), Some(Problem::Off));
    }

    #[test]
    fn a_missing_database_is_not_an_error_of_the_app() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(summary(&dir.path().join(DIR)), Err(Problem::NotInstalled));
        assert_eq!(problem(&dir.path().join(DIR), 45, 8), Some(Problem::NotInstalled));
    }

    #[test]
    fn a_missing_chapter_is_told_apart_from_a_missing_database() {
        let (_d, root) = database();
        assert_eq!(problem(&root, 45, 9), Some(Problem::MissingChapter));
        assert_eq!(problem(&root, 1, 1), Some(Problem::MissingChapter));
    }

    #[test]
    fn every_manifest_field_is_checked() {
        let bad = [
            ("schema", json!(2)),
            ("language", json!("zh-Hans")),
            ("complete", json!(false)),
            ("books", json!(27)),
            ("chapters", json!(260)),
            ("verses", json!(1188)), // fewer than one a chapter
            ("verses", json!("31000")),
            ("notes", json!(-1)),
            ("notes", Value::Null),
        ];
        for (key, value) in bad {
            let (_d, root) = database();
            let mut m = manifest();
            m[key] = value.clone();
            write(&root, "manifest.json", &m);
            assert_eq!(summary(&root), Err(Problem::InvalidDatabase), "{key}: {value}");
            // and nothing is read from a database that failed the check
            assert_eq!(problem(&root, 45, 8), Some(Problem::InvalidDatabase), "{key}: {value}");
        }
    }

    #[test]
    fn a_folder_without_a_manifest_is_invalid() {
        let (_d, root) = database();
        std::fs::remove_file(root.join("manifest.json")).unwrap();
        assert_eq!(summary(&root), Err(Problem::InvalidDatabase));
    }

    #[test]
    fn a_chapter_file_must_be_the_chapter_asked_for() {
        let (_d, root) = database();
        for wrong in [chapter(45, 9), chapter(44, 8)] {
            write(&root, "chapters/45/8.json", &wrong);
            assert_eq!(problem(&root, 45, 8), Some(Problem::InvalidChapter));
        }
    }

    #[test]
    fn damaged_chapters_are_refused() {
        let v = |n: Value, text: Value, notes: Value| json!({"verse": n, "text": text, "notes": notes});
        let bad = [
            json!([]),
            json!([v(json!(0), json!("甲"), json!([]))]),
            json!([v(json!(177), json!("甲"), json!([]))]), // Psalm 119, the longest, has 176
            json!([v(json!(1.5), json!("甲"), json!([]))]),
            json!([v(json!(1), json!(7), json!([]))]),
            json!([v(json!(1), json!("甲"), json!("註"))]),
            json!([v(json!(1), json!("甲"), json!([7]))]),
            json!([{"verse": 1, "text": "甲"}]),
            json!([v(json!(1), json!("甲"), json!([])), v(json!(1), json!("乙"), json!([]))]),
            json!([v(json!(2), json!("甲"), json!([])), v(json!(1), json!("乙"), json!([]))]),
        ];
        for verses in bad {
            let (_d, root) = database();
            write(&root, "chapters/45/8.json", &json!({"book": 45, "chapter": 8, "verses": verses}));
            assert_eq!(problem(&root, 45, 8), Some(Problem::InvalidChapter), "{verses}");
        }
        let (_d, root) = database();
        std::fs::write(root.join("chapters/45/8.json"), [0xffu8, 0xfe]).unwrap();
        assert_eq!(problem(&root, 45, 8), Some(Problem::InvalidChapter));
    }

    fn read_fixture(c: Value) -> Result<Value, Problem> {
        let book = c["book"].as_u64().unwrap() as u32;
        let (_d, root) = database();
        std::fs::create_dir_all(root.join(format!("chapters/{book}"))).unwrap();
        write(&root, &format!("chapters/{book}/3.json"), &c);
        read_chapter(&root, true, book, 3).map(|c| serde_json::to_value(&c).unwrap())
    }

    fn with_heading(book: u32, notes: Value) -> Result<Value, Problem> {
        let mut c = chapter(book, 3);
        c["heading_notes"] = notes;
        read_fixture(c)
    }

    #[test]
    fn psalm_heading_survives_with_or_without_notes() {
        let mut c = chapter(19, 3);
        c["heading"] = json!("測試標題");
        assert_eq!(read_fixture(c.clone()), Ok(c.clone()));
        c["heading_notes"] = json!(["標題註"]);
        assert_eq!(read_fixture(c.clone()), Ok(c));
    }

    #[test]
    fn heading_requires_a_nonblank_string_in_psalms() {
        for (book, bad) in [
            (18, json!("標題")), (20, json!("標題")), (19, json!("")),
            (19, json!(" \n\u{3000}")), (19, Value::Null), (19, json!(7)), (19, json!(["標題"])),
        ] {
            let mut c = chapter(book, 3);
            c["heading"] = bad;
            assert_eq!(read_fixture(c), Err(Problem::InvalidChapter));
        }
    }

    #[test]
    fn a_psalms_heading_notes_reach_the_window_beside_its_verses() {
        let got = with_heading(19, json!(["標題註一", "標題註二"])).expect("a valid psalm");
        assert_eq!(got["heading_notes"], json!(["標題註一", "標題註二"]));
        assert_eq!(got["verses"], chapter(19, 3)["verses"]); // no verse 0, ordinary notes as they were
    }

    #[test]
    fn a_chapter_without_heading_notes_is_sent_as_before() {
        for book in [19, 45] {
            assert_eq!(with_heading(book, json!([])), Ok(chapter(book, 3)), "{book}");
        }
    }

    #[test]
    fn only_psalms_have_heading_notes() {
        for book in [1, 18, 20, 45, 66] {
            assert_eq!(with_heading(book, json!(["標題註"])), Err(Problem::InvalidChapter), "{book}");
        }
    }

    #[test]
    fn damaged_heading_notes_are_refused() {
        // "\u{3000}" is the full-width space of Chinese text
        for bad in [json!([""]), json!(["標題註", " \n\u{3000}"]), json!("標題註"), json!([7]), Value::Null] {
            assert_eq!(with_heading(19, bad.clone()), Err(Problem::InvalidChapter), "{bad}");
        }
    }

    #[test]
    fn a_psalm_has_no_verse_zero() {
        let (_d, root) = database();
        std::fs::create_dir_all(root.join("chapters/19")).unwrap();
        let mut c = chapter(19, 3);
        c["verses"][0]["verse"] = json!(0);
        write(&root, "chapters/19/3.json", &c);
        assert_eq!(problem(&root, 19, 3), Some(Problem::InvalidChapter));
    }

    #[test]
    fn a_huge_file_is_refused() {
        let (_d, root) = database();
        let mut text = chapter(45, 8).to_string(); // valid JSON, only far too long
        text.push_str(&" ".repeat(MAX_CHAPTER as usize));
        std::fs::write(root.join("chapters/45/8.json"), text).unwrap();
        assert_eq!(problem(&root, 45, 8), Some(Problem::InvalidChapter));
    }

    #[test]
    fn references_outside_the_bible_are_refused() {
        let (_d, root) = database();
        for (b, c) in [(0, 1), (67, 1), (45, 0), (45, 151), (u32::MAX, u32::MAX)] {
            assert_eq!(problem(&root, b, c), Some(Problem::BadReference), "{b}/{c}");
        }
    }

    #[cfg(unix)]
    #[test]
    fn links_are_never_followed() {
        use std::os::unix::fs::symlink;
        // each part in turn is moved outside the database and replaced by a link to it
        let parts = [
            ("", Problem::InvalidDatabase),
            ("manifest.json", Problem::InvalidDatabase),
            ("chapters", Problem::InvalidChapter),
            ("chapters/45", Problem::InvalidChapter),
            ("chapters/45/8.json", Problem::InvalidChapter),
        ];
        for (part, want) in parts {
            let (d, root) = database();
            let inside = if part.is_empty() { root.clone() } else { root.join(part) };
            let outside = d.path().join("elsewhere");
            std::fs::rename(&inside, &outside).unwrap();
            symlink(&outside, &inside).unwrap();
            assert_eq!(problem(&root, 45, 8), Some(want), "{part:?}");
        }
    }

    #[test]
    fn problems_reach_the_window_as_plain_codes() {
        assert_eq!(serde_json::to_value(Problem::NotInstalled).unwrap(), json!("not-installed"));
        assert_eq!(serde_json::to_value(Problem::MissingChapter).unwrap(), json!("missing-chapter"));
    }
}
