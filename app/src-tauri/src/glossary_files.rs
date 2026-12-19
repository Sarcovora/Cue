//! Reading and writing the glossary files the interpreter exports and imports. The page never
//! touches the disk: it hands the text to these, after the system's Save or Open dialog.

use std::path::Path;

/// An exported glossary of a few hundred terms is tens of kilobytes; anything over this is not one.
pub const MAX_IMPORT: usize = 1024 * 1024;

pub fn write_export(path: &Path, text: &str) -> Result<(), String> {
    std::fs::write(path, text).map_err(|e| format!("Could not save the file: {e}"))
}

pub fn read_import(path: &Path) -> Result<String, String> {
    let len = std::fs::metadata(path).map_err(|e| format!("Could not open the file: {e}"))?.len();
    if len > MAX_IMPORT as u64 {
        return Err("This file is too big to be a glossary.".into());
    }
    let bytes = std::fs::read(path).map_err(|e| format!("Could not open the file: {e}"))?;
    String::from_utf8(bytes).map_err(|_| "This file is not a Cue glossary.".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn export_then_import_round_trips_chinese() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("Cue glossary 2026-12-19.yaml");
        write_export(&p, "- id: x\n  zh_hant: 神的經綸\n").unwrap();
        assert_eq!(read_import(&p).unwrap(), "- id: x\n  zh_hant: 神的經綸\n");
    }

    #[test]
    fn a_huge_file_is_refused() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("big.yaml");
        std::fs::write(&p, vec![b'a'; MAX_IMPORT + 1]).unwrap();
        assert_eq!(read_import(&p).unwrap_err(), "This file is too big to be a glossary.");
    }

    #[test]
    fn a_binary_file_is_refused() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("photo.yaml");
        std::fs::write(&p, [0xffu8, 0xfe, 0x00]).unwrap();
        assert_eq!(read_import(&p).unwrap_err(), "This file is not a Cue glossary.");
    }
}
