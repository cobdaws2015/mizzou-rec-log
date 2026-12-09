//! Record one sample of MizzouRec facility occupancy. A port of collect.py.
//!
//! Output is meant to be byte-identical to the Python collector, because
//! merge_data.py and summarize.py read these files and the two collectors may
//! both be appending to the same month. In particular:
//!   - CSV rows end in CRLF (Python's csv default).
//!   - is_closed is written "True"/"False" (summarize.py compares to "True").
//!   - pct is Python's round(x, 1) printed as repr, blank when capacity is 0.
//!   - last_seen.json is sorted, 2-space indented, with a trailing newline.
//!
//! Usage: rec-collect [--data DIR] [--input FILE]
//!   --data   where the CSVs and last_seen.json live (default: ./data)
//!   --input  read the API response from FILE instead of the network (testing)

use std::collections::BTreeMap;
use std::env;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Duration;

use chrono::{DateTime, Datelike, NaiveDateTime, Timelike, Utc};
use serde_json::Value;

// Key is lifted from the widget <script src> on mizzourec.missouri.edu, which is
// public and unauthenticated. It identifies the Rec's account, not a person.
const API: &str = "https://goboardapi.azurewebsites.net/api/FacilityCount/GetCountsByAccount\
                   ?AccountAPIKey=2f852228-dca5-4073-bc3b-cf378f4d0e31";

const FIELDS: [&str; 12] = [
    "published_at", "weekday", "hour", "minute", "location_id", "location",
    "facility", "count", "capacity", "pct", "is_closed", "collected_at",
];

type State = BTreeMap<String, Value>;

fn main() -> ExitCode {
    let mut data_dir = PathBuf::from("data");
    let mut input: Option<PathBuf> = None;
    let mut args = env::args().skip(1);
    while let Some(a) = args.next() {
        match a.as_str() {
            "--data" => data_dir = args.next().expect("--data needs a path").into(),
            "--input" => input = Some(args.next().expect("--input needs a path").into()),
            _ => {
                eprintln!("usage: rec-collect [--data DIR] [--input FILE]");
                return ExitCode::from(2);
            }
        }
    }

    match run(&data_dir, input.as_deref()) {
        Ok(()) => ExitCode::SUCCESS,
        // Local I/O failures (disk, permissions) are real faults, unlike a bad poll.
        Err(e) => {
            eprintln!("error: {e}");
            ExitCode::FAILURE
        }
    }
}

fn fetch(input: Option<&Path>) -> Result<Value, String> {
    if let Some(path) = input {
        let text = fs::read_to_string(path).map_err(|e| e.to_string())?;
        return serde_json::from_str(&text).map_err(|e| e.to_string());
    }
    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(30))
        .user_agent("mizzou-rec-log")
        .build()
        .map_err(|e| e.to_string())?;
    let body = client
        .get(API)
        .send()
        .and_then(|r| r.error_for_status())
        .and_then(|r| r.text())
        .map_err(|e| e.to_string())?;
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

fn run(data_dir: &Path, input: Option<&Path>) -> Result<(), Box<dyn std::error::Error>> {
    // A bad poll is not worth failing over: say so and exit 0, as collect.py does.
    let records = match fetch(input) {
        Ok(Value::Array(v)) if !v.is_empty() => v,
        Ok(_) => {
            eprintln!("no records returned");
            return Ok(());
        }
        Err(e) => {
            eprintln!("fetch failed: {e}");
            return Ok(());
        }
    };

    let state_path = data_dir.join("last_seen.json");
    let mut state: State = match fs::read_to_string(&state_path) {
        Ok(text) => serde_json::from_str(&text)?,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => State::new(),
        Err(e) => return Err(e.into()),
    };

    let collected_at = Utc::now().format("%Y-%m-%dT%H:%M:%S+00:00").to_string();
    let mut fresh: Vec<[String; 12]> = Vec::new();

    for r in &records {
        let published = text(r.get("LastUpdatedDateAndTime")).trim().to_string();
        let loc_id = match r.get("LocationId") {
            None | Some(Value::Null) => "None".to_string(), // str(None), as Python does
            Some(v) => text(Some(v)),
        };
        if published.is_empty() {
            continue;
        }
        // Same reading as last time means the Rec has not re-counted this room.
        if state.get(&loc_id).and_then(Value::as_str) == Some(published.as_str()) {
            continue;
        }
        let Some(ts) = parse_iso(&published) else { continue };

        let (count_n, count_s) = number_or_zero(r.get("LastCount"));
        let (cap_n, cap_s) = number_or_zero(r.get("TotalCapacity"));
        // The API's own PercetageCapacity is often 0 when LastCount is not, so
        // compute it rather than trusting it. (Typo is theirs.)
        let pct = if cap_n != 0.0 { py_round1(100.0 * count_n / cap_n) } else { String::new() };

        fresh.push([
            published.clone(),
            ts.weekday().num_days_from_monday().to_string(),
            ts.hour().to_string(),
            ts.minute().to_string(),
            loc_id.clone(),
            text(r.get("LocationName")),
            text(r.get("FacilityName")),
            count_s,
            cap_s,
            pct,
            if truthy(r.get("IsClosed")) { "True" } else { "False" }.to_string(),
            collected_at.clone(),
        ]);
        state.insert(loc_id, Value::String(published));
    }

    if fresh.is_empty() {
        println!("no new counts");
        return Ok(());
    }

    fs::create_dir_all(data_dir)?;
    // Bucket by the month the Rec published in, so a row recorded either side
    // of midnight on the 1st files under the month it belongs to. Keep months
    // in first-seen order, like Python's dict.
    let mut by_month: Vec<(String, Vec<&[String; 12]>)> = Vec::new();
    for row in &fresh {
        let month: String = row[0].chars().take(7).collect();
        match by_month.iter_mut().find(|(m, _)| *m == month) {
            Some((_, rows)) => rows.push(row),
            None => by_month.push((month, vec![row])),
        }
    }

    for (month, rows) in &by_month {
        let path = data_dir.join(format!("{month}.csv"));
        let new_file = !path.exists();
        let file = OpenOptions::new().create(true).append(true).open(&path)?;
        let mut w = csv::WriterBuilder::new()
            .terminator(csv::Terminator::CRLF)
            .quote_style(csv::QuoteStyle::Necessary)
            .from_writer(file);
        if new_file {
            w.write_record(FIELDS)?;
        }
        for row in rows {
            w.write_record(row.iter())?;
        }
        w.flush()?;
    }

    let mut json = serde_json::to_string_pretty(&state)?;
    json.push('\n');
    fs::write(&state_path, json)?;
    println!("wrote {} new rows across {} file(s)", fresh.len(), by_month.len());

    // Let the workflow decide whether to commit without re-running git status.
    if let Ok(out) = env::var("GITHUB_OUTPUT") {
        let mut f = OpenOptions::new().create(true).append(true).open(out)?;
        writeln!(f, "changed=true")?;
    }
    Ok(())
}

/// A JSON value as Python's csv module would write it: None as "", strings
/// as-is, everything else through its JSON text.
fn text(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Bool(b)) => if *b { "True" } else { "False" }.to_string(),
        Some(other) => other.to_string(),
    }
}

fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64() != Some(0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// `r.get(key) or 0` for a numeric field: the number, and how Python prints it.
fn number_or_zero(v: Option<&Value>) -> (f64, String) {
    match v.and_then(Value::as_f64) {
        Some(n) if n != 0.0 => (n, text(v)),
        _ => (0.0, "0".to_string()),
    }
}

/// Python's round(x, 1) followed by repr. Rust's `{:.1}` rounds the exact
/// binary value half-to-even, which is what CPython's round() does too; the
/// fixture test in tests/ checks that claim across every realistic ratio.
fn py_round1(x: f64) -> String {
    let s = format!("{x:.1}");
    if s == "-0.0" { "0.0".to_string() } else { s }
}

/// datetime.fromisoformat for the shapes the Rec sends: naive local time with
/// 0 to 3 fractional digits, plus offset-bearing forms just in case.
fn parse_iso(s: &str) -> Option<NaiveDateTime> {
    for fmt in ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%d %H:%M:%S%.f", "%Y-%m-%dT%H:%M"] {
        if let Ok(t) = NaiveDateTime::parse_from_str(s, fmt) {
            return Some(t);
        }
    }
    DateTime::parse_from_rfc3339(s).ok().map(|t| t.naive_local())
}
