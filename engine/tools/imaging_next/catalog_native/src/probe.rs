// Research-only probe for CR-65F-SQL-80D7. Runs inside the extracted
// production `catalog_db` module as `catalog_db::probe`: every read/write to
// the synthetic database goes through the production pool, command bodies,
// transactions and serde helpers. A is the existing v3 schema; B adds only
// `entries_flag_path` via `ADD_INDEX`.
use super::*;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::time::Instant;

#[path = "probe/response_trial.rs"]
pub(crate) mod response_trial;

const SEED: u64 = 65080;
const PICK_PAGE: usize = 500;
const SNAPSHOT_PAGE: usize = 1000;
const INDEX_NAME: &str = "entries_flag_path";
const DROP_INDEX: &str = "DROP INDEX entries_flag_path";
const INITIAL_UPDATED_AT: i64 = 1_800_000_000_000;
const EXPECTED_SQLITE_VERSION: &str = "3.55.0";
const WARMED: [&str; 5] = ["first", "deep", "walk", "snapshot", "control"];

struct CaseSpec {
    rows: usize,
    pick_percent: usize,
    clustered: bool,
    write_batch: usize,
}

fn case_spec(case: &str) -> Result<CaseSpec, String> {
    match case {
        "smoke" => Ok(CaseSpec {
            rows: 1_500,
            pick_percent: 60,
            clustered: false,
            write_batch: 60,
        }),
        "small" => Ok(CaseSpec {
            rows: 6_000,
            pick_percent: 20,
            clustered: false,
            write_batch: 300,
        }),
        "primary" => Ok(CaseSpec {
            rows: 100_000,
            pick_percent: 20,
            clustered: false,
            write_batch: 1_000,
        }),
        "sparse" => Ok(CaseSpec {
            rows: 100_000,
            pick_percent: 2,
            clustered: false,
            write_batch: 1_000,
        }),
        "cluster" => Ok(CaseSpec {
            rows: 100_000,
            pick_percent: 60,
            clustered: true,
            write_batch: 1_000,
        }),
        other => Err(format!("unknown probe case: {other}")),
    }
}

struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Self {
        Self(seed)
    }

    fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    fn below(&mut self, n: usize) -> usize {
        if n <= 1 {
            0
        } else {
            (self.next_u64() % n as u64) as usize
        }
    }
}

fn elapsed_ms(started: Instant) -> Result<f64, String> {
    let ms = started.elapsed().as_secs_f64() * 1_000.0;
    if ms.is_finite() && ms > 0.0 {
        Ok(ms)
    } else {
        Err(format!("non-positive elapsed time: {ms}"))
    }
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hasher
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

fn canonical_json(value: &Value) -> String {
    match value {
        Value::Null => "null".to_string(),
        Value::Bool(true) => "true".to_string(),
        Value::Bool(false) => "false".to_string(),
        Value::Number(n) => n.to_string(),
        Value::String(s) => serde_json::to_string(s).expect("JSON string serialization"),
        Value::Array(items) => {
            let mut out = String::from("[");
            for (i, item) in items.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                out.push_str(&canonical_json(item));
            }
            out.push(']');
            out
        }
        Value::Object(map) => {
            let mut entries: Vec<(&String, &Value)> = map.iter().collect();
            entries.sort_by(|a, b| a.0.cmp(b.0));
            let mut out = String::from("{");
            for (i, (key, val)) in entries.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                out.push_str(&serde_json::to_string(key).expect("JSON key serialization"));
                out.push(':');
                out.push_str(&canonical_json(val));
            }
            out.push('}');
            out
        }
    }
}

fn canonical_sha(value: &Value) -> String {
    sha256_hex(canonical_json(value).as_bytes())
}

struct Digester(Sha256);

impl Digester {
    fn new(tag: &str) -> Self {
        let mut hasher = Sha256::new();
        hasher.update(tag.as_bytes());
        hasher.update([0]);
        Self(hasher)
    }

    fn feed_usize(&mut self, value: usize) {
        self.0.update((value as u64).to_le_bytes());
    }

    fn feed_str(&mut self, value: &str) {
        self.0.update((value.len() as u64).to_le_bytes());
        self.0.update(value.as_bytes());
    }

    fn feed_value(&mut self, value: &Value) {
        let text = canonical_json(value);
        self.feed_str(&text);
    }

    fn finish(self) -> String {
        self.0
            .finalize()
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()
    }
}

fn keys_match(value: &Value, expected: &[&str]) -> bool {
    let Some(obj) = value.as_object() else {
        return false;
    };
    obj.len() == expected.len() && expected.iter().all(|key| obj.contains_key(*key))
}

fn normalize_path_key(path: &str) -> String {
    path.replace('\\', "/").trim_end_matches('/').to_lowercase()
}

fn wal_path(sqlite_path: &Path) -> PathBuf {
    let mut os = sqlite_path.as_os_str().to_os_string();
    os.push("-wal");
    PathBuf::from(os)
}

fn file_len(path: &Path) -> u64 {
    fs::metadata(path).map(|md| md.len()).unwrap_or(0)
}

#[derive(Clone)]
struct OracleRow {
    value: Value,
    folder_key: String,
    rating: i64,
    flag: String,
    label: String,
    edited: bool,
    lens: Option<String>,
    iso: Option<f64>,
    film_stock: Option<String>,
}

fn normalize_oracle_row(value: Value) -> Result<OracleRow, String> {
    let path = value
        .get("path")
        .and_then(Value::as_str)
        .unwrap_or_default();
    if path.is_empty() {
        return Err("oracle entry has empty path".to_string());
    }
    let folder_key = value
        .get("folder")
        .and_then(Value::as_str)
        .map(normalize_path_key)
        .unwrap_or_default();
    let rating = value
        .get("rating")
        .and_then(Value::as_f64)
        .filter(|v| v.is_finite())
        .map(|v| v.round() as i64)
        .filter(|v| (0..=5).contains(v))
        .unwrap_or(0);
    let flag = match value.get("flag").and_then(Value::as_str) {
        Some("pick") => "pick",
        Some("reject") => "reject",
        _ => "none",
    }
    .to_string();
    let label = match value.get("label").and_then(Value::as_str) {
        Some("red") => "red",
        Some("yellow") => "yellow",
        Some("green") => "green",
        Some("blue") => "blue",
        Some("purple") => "purple",
        _ => "none",
    }
    .to_string();
    let edited = value.get("edited").and_then(Value::as_bool) == Some(true);
    let lens = value
        .pointer("/shooting/lens")
        .and_then(Value::as_str)
        .map(str::to_string);
    let iso = value
        .pointer("/shooting/iso")
        .and_then(Value::as_f64)
        .filter(|v| *v > 0.0);
    let film_stock = value
        .get("filmStock")
        .and_then(Value::as_str)
        .map(str::to_string);
    Ok(OracleRow {
        value,
        folder_key,
        rating,
        flag,
        label,
        edited,
        lens,
        iso,
        film_stock,
    })
}

struct Oracle {
    entries: BTreeMap<String, OracleRow>,
    order: Vec<String>,
    folders: Vec<Value>,
    collections: Vec<Value>,
    smart_collections: Vec<Value>,
    last_view: Value,
    last_selection: Value,
    updated_at: i64,
    agent_revision: u64,
}

struct QueryFilters {
    after: String,
    limit: usize,
    rating_min: i64,
    flag: Option<String>,
    label: Option<String>,
    edited_only: bool,
    lens: Option<String>,
    iso: Option<f64>,
    film_stock: Option<String>,
    folder_key: Option<String>,
    collection_keys: Option<HashSet<String>>,
}

impl Oracle {
    fn apply_upserts(&mut self, entries: &[Value], updated_at: i64) -> Result<(), String> {
        for value in entries {
            let row = normalize_oracle_row(value.clone())?;
            let path = row
                .value
                .get("path")
                .and_then(Value::as_str)
                .ok_or("oracle entry missing path")?
                .to_string();
            if !self.entries.contains_key(&path) {
                self.order.push(path.clone());
            }
            self.entries.insert(path, row);
        }
        self.updated_at = updated_at;
        Ok(())
    }

    fn pick_keys(&self) -> Vec<String> {
        self.entries
            .iter()
            .filter(|(_, row)| row.flag == "pick")
            .map(|(path, _)| path.clone())
            .collect()
    }

    fn parse_filters(&self, query: &Value) -> Result<QueryFilters, String> {
        let obj = query.as_object().ok_or("oracle: query is not an object")?;
        let limit = match obj.get("limit") {
            None | Some(Value::Null) => 200usize,
            Some(value) => value.as_u64().ok_or("oracle: invalid limit")? as usize,
        };
        if !(1..=1000).contains(&limit) {
            return Err("oracle: limit out of range".to_string());
        }
        let rating_min = match obj.get("ratingMin") {
            None | Some(Value::Null) => 0i64,
            Some(value) => value.as_u64().ok_or("oracle: invalid ratingMin")? as i64,
        };
        if rating_min > 5 {
            return Err("oracle: ratingMin out of range".to_string());
        }
        let flag = match obj.get("flag") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let raw = value.as_str().ok_or("oracle: invalid flag")?;
                if !matches!(raw, "none" | "pick" | "reject") {
                    return Err(format!("oracle: invalid flag {raw}"));
                }
                Some(raw.to_string())
            }
        };
        let label = match obj.get("label") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let raw = value.as_str().ok_or("oracle: invalid label")?;
                if !matches!(raw, "none" | "red" | "yellow" | "green" | "blue" | "purple") {
                    return Err(format!("oracle: invalid label {raw}"));
                }
                Some(raw.to_string())
            }
        };
        let edited_only = match obj.get("editedOnly") {
            None | Some(Value::Null) => false,
            Some(value) => value.as_bool().ok_or("oracle: invalid editedOnly")?,
        };
        let lens = match obj.get("lens") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let raw = value.as_str().ok_or("oracle: invalid lens")?;
                if raw.is_empty() {
                    None
                } else {
                    Some(raw.to_string())
                }
            }
        };
        let iso = match obj.get("iso") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let v = value.as_f64().ok_or("oracle: invalid iso")?;
                if !v.is_finite() || v <= 0.0 {
                    return Err("oracle: invalid iso".to_string());
                }
                Some(v)
            }
        };
        let film_stock = match obj.get("filmStock") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let raw = value.as_str().ok_or("oracle: invalid filmStock")?;
                if raw.is_empty() {
                    None
                } else {
                    Some(raw.to_string())
                }
            }
        };
        let folder_key = match obj.get("folder") {
            None | Some(Value::Null) => None,
            Some(value) => Some(normalize_path_key(
                value.as_str().ok_or("oracle: invalid folder")?,
            )),
        };
        let collection_keys = match obj.get("collectionId") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let id = value.as_str().ok_or("oracle: invalid collectionId")?;
                let mut keys = HashSet::new();
                for collection in &self.collections {
                    if collection.get("id").and_then(Value::as_str) == Some(id)
                        && let Some(paths) = collection.get("paths").and_then(Value::as_array)
                    {
                        for path in paths {
                            if let Some(text) = path.as_str() {
                                keys.insert(text.to_lowercase());
                            }
                        }
                    }
                }
                Some(keys)
            }
        };
        let after = match obj.get("after") {
            None | Some(Value::Null) => String::new(),
            Some(value) => value
                .as_str()
                .ok_or("oracle: invalid after cursor")?
                .to_string(),
        };
        Ok(QueryFilters {
            after,
            limit,
            rating_min,
            flag,
            label,
            edited_only,
            lens,
            iso,
            film_stock,
            folder_key,
            collection_keys,
        })
    }

    fn matches(&self, path: &str, row: &OracleRow, filters: &QueryFilters) -> bool {
        if !(path > filters.after.as_str()) {
            return false;
        }
        if let Some(folder) = &filters.folder_key {
            let inside = row.folder_key == *folder
                || row
                    .folder_key
                    .strip_prefix(folder.as_str())
                    .is_some_and(|rest| rest.starts_with('/'));
            if !inside {
                return false;
            }
        }
        if filters.rating_min > 0 && row.rating < filters.rating_min {
            return false;
        }
        if let Some(flag) = &filters.flag
            && row.flag != *flag
        {
            return false;
        }
        if let Some(label) = &filters.label
            && row.label != *label
        {
            return false;
        }
        if filters.edited_only && !row.edited {
            return false;
        }
        if let Some(lens) = &filters.lens
            && row.lens.as_deref() != Some(lens.as_str())
        {
            return false;
        }
        if let Some(iso) = filters.iso
            && row.iso != Some(iso)
        {
            return false;
        }
        if let Some(stock) = &filters.film_stock
            && row.film_stock.as_deref() != Some(stock.as_str())
        {
            return false;
        }
        if let Some(keys) = &filters.collection_keys
            && !keys.contains(&path.to_lowercase())
        {
            return false;
        }
        true
    }

    fn matching_paths_for<'a>(&'a self, filters: &QueryFilters) -> Vec<&'a str> {
        self.entries
            .iter()
            .filter(|(path, row)| self.matches(path.as_str(), row, filters))
            .map(|(path, _)| path.as_str())
            .collect()
    }

    fn query_page(&self, query: &Value) -> Result<(Vec<Value>, Option<String>), String> {
        let filters = self.parse_filters(query)?;
        let paths = self.matching_paths_for(&filters);
        if paths.len() > filters.limit {
            let entries = paths[..filters.limit]
                .iter()
                .map(|path| self.entries[*path].value.clone())
                .collect();
            let cursor = Some(paths[filters.limit - 1].to_string());
            Ok((entries, cursor))
        } else {
            let entries = paths
                .iter()
                .map(|path| self.entries[*path].value.clone())
                .collect();
            Ok((entries, None))
        }
    }

    fn snapshot_page_oracle(
        &self,
        limit: usize,
        after_row: i64,
    ) -> Result<(Vec<Value>, Option<i64>), String> {
        if !(1..=1000).contains(&limit) || after_row < 0 {
            return Err("oracle: invalid snapshot cursor".to_string());
        }
        let start = after_row as usize;
        let mut entries = Vec::new();
        let mut last_row = after_row;
        let mut next_row = None;
        for (index, path) in self.order.iter().enumerate().skip(start) {
            if entries.len() == limit {
                next_row = Some(last_row);
                break;
            }
            entries.push(self.entries[path].value.clone());
            last_row = (index + 1) as i64;
        }
        Ok((entries, next_row))
    }

    fn document_meta(&self) -> Value {
        json!({
            "version": 1.0_f64,
            "folders": self.folders.clone(),
            "collections": self.collections.clone(),
            "smartCollections": self.smart_collections.clone(),
            "lastView": self.last_view.clone(),
            "lastSelection": self.last_selection.clone(),
            "updatedAt": self.updated_at,
            "agentRevision": self.agent_revision,
        })
    }
}

#[allow(clippy::too_many_arguments)]
fn entry_value(
    path: &str,
    folder: &str,
    name: &str,
    rank: usize,
    flag: &str,
    rating: i64,
    label: &str,
    edited: bool,
    film_stock: Option<&str>,
    title: String,
    caption: String,
) -> Value {
    let cameras = ["Sony ILCE-7M4", "Fujifilm X-T5", "Nikon Z8"];
    let lenses = [
        "FE 35mm F1.4 GM",
        "FE 85mm F1.8",
        "XF 33mm F1.4 R LM WR",
        "NIKKOR Z 50mm f/1.8 S",
    ];
    let isos = [100_i64, 400, 800, 1600, 3200];
    let focals = [24.0_f64, 35.0, 50.0, 85.0];
    let apertures = [1.4_f64, 1.8, 2.8, 4.0];
    let shutters = [0.001_f64, 0.002, 0.004, 0.008];
    let formats = ["ARW", "NEF", "RAF", "DNG"];
    let roll = rank / 1000 + 1;
    let captured_at = format!(
        "2026:12:{:02} {:02}:{:02}:00",
        1 + (rank % 28),
        (rank * 7) % 24,
        (rank * 13) % 60
    );
    let size = 18_000_000_u64 + ((rank as u64 * 7919) % 8_000_000);
    let mtime_ms = 1_790_000_000_000_i64 + ((rank as i64 * 1337) % 90_000_000);
    let imported_at = 1_795_000_000_000_i64 + ((rank as i64 * 97) % 10_000_000);
    let film = match film_stock {
        Some(stock) => Value::String(stock.to_string()),
        None => Value::Null,
    };
    json!({
        "path": path,
        "name": name,
        "folder": folder,
        "size": size,
        "mtimeMs": mtime_ms,
        "importedAt": imported_at,
        "rating": rating,
        "flag": flag,
        "label": label,
        "capturedAt": captured_at,
        "edited": edited,
        "thumb": rank.is_multiple_of(3),
        "keywords": ["synthetic", format!("roll-{roll:04}")],
        "title": title,
        "caption": caption,
        "shooting": {
            "camera": cameras[rank % cameras.len()],
            "lens": lenses[rank % lenses.len()],
            "focalMm": focals[rank % focals.len()],
            "aperture": apertures[rank % apertures.len()],
            "shutterSeconds": shutters[rank % shutters.len()],
            "iso": isos[rank % isos.len()],
            "fileFormat": formats[rank % formats.len()],
        },
        "filmStock": film,
        "futureField": {
            "precise": 0.1234567890123456_f64,
            "keep": [true, "✓"],
            "rank": rank,
        },
    })
}

struct Fixture {
    catalog: Value,
    oracle: Oracle,
    initial_rows: usize,
    initial_picks: usize,
    pick_keys: Vec<String>,
}

fn build_fixture(case: &str, spec: &CaseSpec) -> Result<Fixture, String> {
    let rows = spec.rows;
    let mut raw: Vec<(String, String, String)> = Vec::with_capacity(rows);
    for i in 0..rows {
        let roll = i / 1000 + 1;
        let frame = i % 1000 + 1;
        let (folder, name) = if i % 23 == 0 {
            (
                format!("D:\\合成\\{case}\\卷-{roll:04}"),
                format!("帧-{frame:06}.ARW"),
            )
        } else {
            (
                format!("D:\\Synthetic\\{case}\\Roll-{roll:04}"),
                format!("Frame-{frame:06}.ARW"),
            )
        };
        let path = format!("{folder}\\{name}");
        raw.push((path, folder, name));
    }
    let mut sorted: Vec<usize> = (0..rows).collect();
    sorted.sort_by(|&a, &b| raw[a].0.as_bytes().cmp(raw[b].0.as_bytes()));
    let picks = rows * spec.pick_percent / 100;
    if picks == 0 || picks > rows {
        return Err(format!("invalid pick count {picks} for {rows} rows"));
    }
    let mut pick_ranks = std::collections::BTreeSet::new();
    if spec.clustered {
        let start = (rows - picks) / 2;
        for rank in start..start + picks {
            pick_ranks.insert(rank);
        }
    } else {
        let offset = rows / (2 * picks);
        for j in 0..picks {
            let rank = (j * rows) / picks + offset;
            if rank >= rows {
                return Err(format!("pick rank {rank} out of range for {rows} rows"));
            }
            pick_ranks.insert(rank);
        }
    }
    if pick_ranks.len() != picks {
        return Err(format!(
            "pick rank construction produced {} ranks, expected {picks}",
            pick_ranks.len()
        ));
    }
    let labels = ["none", "red", "yellow", "green", "blue", "purple"];
    let films = [
        None,
        Some("kodak_portra_400"),
        Some("kodak_gold_200"),
        Some("kodak_vision3_50d"),
    ];
    let mut by_index: Vec<Option<Value>> = vec![None; rows];
    for (rank, &original_index) in sorted.iter().enumerate() {
        let (path, folder, name) = &raw[original_index];
        let flag = if pick_ranks.contains(&rank) {
            "pick"
        } else if rank % 7 == 0 {
            "reject"
        } else {
            "none"
        };
        let rating = ((rank * 5 + 2) % 6) as i64;
        let label = labels[(rank * 3 + 1) % labels.len()];
        let edited = rank % 5 == 0;
        let value = entry_value(
            path,
            folder,
            name,
            rank,
            flag,
            rating,
            label,
            edited,
            films[rank % films.len()],
            format!("Frame {original_index:06}"),
            String::new(),
        );
        by_index[original_index] = Some(value);
    }
    let mut order_idx: Vec<usize> = (0..rows).collect();
    let mut rng = Rng::new(SEED);
    for i in (1..rows).rev() {
        let j = rng.below(i + 1);
        order_idx.swap(i, j);
    }
    let mut entries_in_order = Vec::with_capacity(rows);
    let mut oracle_entries = BTreeMap::new();
    let mut oracle_order = Vec::with_capacity(rows);
    for index in order_idx {
        let value = by_index[index].take().ok_or("duplicate fixture index")?;
        let path = value
            .get("path")
            .and_then(Value::as_str)
            .ok_or("fixture entry missing path")?
            .to_string();
        let row = normalize_oracle_row(value.clone())?;
        oracle_order.push(path.clone());
        oracle_entries.insert(path, row);
        entries_in_order.push(value);
    }
    let mut folder_paths = std::collections::BTreeSet::new();
    for row in oracle_entries.values() {
        if let Some(folder) = row.value.get("folder").and_then(Value::as_str) {
            folder_paths.insert(folder.to_string());
        }
    }
    let mut folders = Vec::new();
    for (index, folder) in folder_paths.into_iter().enumerate() {
        folders.push(json!({"path": folder, "addedAt": 100 + index as i64}));
    }
    let mut collection_paths = Vec::new();
    for path in &oracle_order {
        if oracle_entries[path].flag == "pick" {
            collection_paths.push(Value::String(path.clone()));
            if collection_paths.len() >= 12 {
                break;
            }
        }
    }
    if let Some(first) = collection_paths.first().and_then(Value::as_str) {
        collection_paths.push(Value::String(first.to_lowercase()));
    }
    let collections = vec![json!({
        "id": "synthetic-keep",
        "name": "Synthetic keep",
        "paths": collection_paths,
    })];
    let smart_collections = vec![json!({
        "id": "synthetic-smart",
        "name": "Synthetic smart",
        "filters": {"ratingMin": 4, "flag": "pick"},
    })];
    let oracle = Oracle {
        entries: oracle_entries,
        order: oracle_order,
        folders: folders.clone(),
        collections: collections.clone(),
        smart_collections: smart_collections.clone(),
        last_view: json!("library"),
        last_selection: Value::Null,
        updated_at: INITIAL_UPDATED_AT,
        agent_revision: 0,
    };
    let pick_keys = oracle.pick_keys();
    if pick_keys.len() != picks {
        return Err(format!(
            "oracle pick count {} != expected {picks}",
            pick_keys.len()
        ));
    }
    let catalog = json!({
        "version": 1,
        "folders": folders,
        "entries": entries_in_order,
        "collections": collections,
        "smartCollections": smart_collections,
        "lastView": "library",
        "lastSelection": Value::Null,
        "updatedAt": INITIAL_UPDATED_AT,
    });
    Ok(Fixture {
        catalog,
        oracle,
        initial_rows: rows,
        initial_picks: picks,
        pick_keys,
    })
}

fn check_query_page_against_expected(
    actual: &Value,
    expected: &(Vec<Value>, Option<String>),
) -> Result<(), String> {
    if !keys_match(actual, &["entries", "nextCursor"]) {
        return Err(format!("query page keys mismatch: {actual}"));
    }
    let entries = actual
        .get("entries")
        .and_then(Value::as_array)
        .ok_or("query page entries is not an array")?;
    if entries.len() != expected.0.len() {
        return Err(format!(
            "query page length {} != expected {}",
            entries.len(),
            expected.0.len()
        ));
    }
    for (index, (actual, expected)) in entries.iter().zip(expected.0.iter()).enumerate() {
        if actual != expected {
            return Err(format!("query page entry {index} mismatch"));
        }
    }
    match (&expected.1, actual.get("nextCursor")) {
        (None, Some(Value::Null)) => Ok(()),
        (Some(expected), Some(Value::String(actual))) if actual == expected => Ok(()),
        (expected_cursor, actual_cursor) => Err(format!(
            "query page nextCursor mismatch: actual {actual_cursor:?}, expected {expected_cursor:?}"
        )),
    }
}

fn validate_single_page(
    actual: &Value,
    oracle: &Oracle,
    query: &Value,
    label: &str,
) -> Result<String, String> {
    let expected = oracle.query_page(query)?;
    check_query_page_against_expected(actual, &expected)
        .map_err(|error| format!("{label}: {error}"))?;
    Ok(canonical_sha(actual))
}

fn validate_load_page_value(
    page: &Value,
    oracle: &Oracle,
    limit: usize,
    after_row: i64,
    label: &str,
) -> Result<(), String> {
    let (chunk, next_row) = oracle.snapshot_page_oracle(limit, after_row)?;
    if after_row == 0 {
        if !keys_match(
            page,
            &[
                "version",
                "folders",
                "entries",
                "collections",
                "smartCollections",
                "lastView",
                "lastSelection",
                "updatedAt",
                "agentRevision",
                "nextRow",
            ],
        ) {
            return Err(format!("{label}: first snapshot page keys mismatch"));
        }
        let meta = oracle.document_meta();
        for key in [
            "folders",
            "collections",
            "smartCollections",
            "lastView",
            "lastSelection",
        ] {
            if page.get(key) != meta.get(key) {
                return Err(format!("{label}: first snapshot page field {key} mismatch"));
            }
        }
        if page.get("version").and_then(Value::as_f64) != Some(1.0) {
            return Err(format!("{label}: first snapshot page version mismatch"));
        }
        let updated_at = page.get("updatedAt").and_then(Value::as_i64);
        if updated_at != Some(oracle.updated_at) {
            return Err(format!(
                "{label}: first snapshot page updatedAt mismatch: {updated_at:?} != {}",
                oracle.updated_at
            ));
        }
    } else if !keys_match(page, &["entries", "nextRow", "agentRevision"]) {
        return Err(format!("{label}: snapshot page keys mismatch"));
    }
    if page.get("agentRevision").and_then(Value::as_u64) != Some(oracle.agent_revision) {
        return Err(format!("{label}: snapshot page agentRevision mismatch"));
    }
    let entries = page
        .get("entries")
        .and_then(Value::as_array)
        .ok_or_else(|| format!("{label}: snapshot entries is not an array"))?;
    if entries.len() != chunk.len() {
        return Err(format!(
            "{label}: snapshot page length {} != expected {}",
            entries.len(),
            chunk.len()
        ));
    }
    for (index, (actual, expected)) in entries.iter().zip(chunk.iter()).enumerate() {
        if actual != expected {
            return Err(format!("{label}: snapshot entry {index} mismatch"));
        }
    }
    match (next_row, page.get("nextRow")) {
        (None, Some(Value::Null)) => Ok(()),
        (Some(expected), Some(Value::Number(actual))) if actual.as_i64() == Some(expected) => {
            Ok(())
        }
        (expected, actual) => Err(format!(
            "{label}: snapshot nextRow mismatch: actual {actual:?}, expected {expected:?}"
        )),
    }
}

struct WalkBoundary {
    len: usize,
    cursor: Value,
}

struct WalkSample {
    ms: f64,
    entries: Vec<Value>,
    pages: Vec<WalkBoundary>,
    page_keys: Vec<Vec<String>>,
}

fn collect_walk_sample(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    base_query: &Value,
) -> Result<WalkSample, String> {
    let started = Instant::now();
    let mut entries = Vec::new();
    let mut pages = Vec::new();
    let mut page_keys = Vec::new();
    let mut after: Option<String> = None;
    let mut guard = 0usize;
    loop {
        guard += 1;
        if guard > 10_000 {
            return Err("walk page guard exceeded".to_string());
        }
        let mut query = base_query.clone();
        if let Some(cursor) = &after {
            query["after"] = Value::String(cursor.clone());
        }
        let page = query_wire(db, pool, &query)?;
        let Value::Object(mut obj) = page else {
            return Err("walk page is not an object".to_string());
        };
        let keys: Vec<String> = obj.keys().cloned().collect();
        page_keys.push(keys);
        let entries_value = obj.remove("entries").ok_or("walk page missing entries")?;
        let Value::Array(mut page_entries) = entries_value else {
            return Err("walk page entries is not an array".to_string());
        };
        let len = page_entries.len();
        entries.append(&mut page_entries);
        let cursor = obj
            .remove("nextCursor")
            .ok_or("walk page missing nextCursor")?;
        let next = match &cursor {
            Value::Null => None,
            Value::String(text) => Some(text.clone()),
            other => return Err(format!("walk page invalid nextCursor: {other}")),
        };
        if let Some(next_cursor) = &next
            && let Some(previous) = &after
            && next_cursor <= previous
        {
            return Err(format!(
                "walk cursor did not advance: {previous:?} -> {next_cursor:?}"
            ));
        }
        pages.push(WalkBoundary { len, cursor });
        if next.is_none() {
            break;
        }
        after = next;
    }
    let ms = elapsed_ms(started)?;
    Ok(WalkSample {
        ms,
        entries,
        pages,
        page_keys,
    })
}

fn validate_walk_sample(
    mut sample: WalkSample,
    oracle: &Oracle,
    query: &Value,
    label: &str,
) -> Result<(String, usize), String> {
    if !(sample.ms.is_finite() && sample.ms > 0.0) {
        return Err(format!("{label}: invalid elapsed time {}", sample.ms));
    }
    if query.get("after").is_some() {
        return Err(format!("{label}: walk query must not pin an after cursor"));
    }
    let filters = oracle.parse_filters(query)?;
    let paths = oracle.matching_paths_for(&filters);
    let total = paths.len();
    let expected_pages = if total == 0 {
        1
    } else {
        total.div_ceil(filters.limit)
    };
    if sample.pages.len() != expected_pages {
        return Err(format!(
            "{label}: walk page count {} != expected {expected_pages}",
            sample.pages.len()
        ));
    }
    if sample.page_keys.len() != expected_pages {
        return Err(format!("{label}: walk key count mismatch"));
    }
    for keys in &mut sample.page_keys {
        keys.sort_unstable();
    }
    let expected_keys = vec!["entries".to_string(), "nextCursor".to_string()];
    let mut page_sum = 0usize;
    for (index, boundary) in sample.pages.iter().enumerate() {
        if sample.page_keys[index] != expected_keys {
            return Err(format!(
                "{label}: walk page {index} keys mismatch: {:?}",
                sample.page_keys[index]
            ));
        }
        let start = index * filters.limit;
        let end = ((index + 1) * filters.limit).min(total);
        let expected_len = end - start;
        if boundary.len != expected_len {
            return Err(format!(
                "{label}: walk page {index} length {} != expected {expected_len}",
                boundary.len
            ));
        }
        let expected_cursor = if end < total {
            Value::String(paths[end - 1].to_string())
        } else {
            Value::Null
        };
        if boundary.cursor != expected_cursor {
            return Err(format!(
                "{label}: walk page {index} cursor mismatch: actual {:?}, expected {expected_cursor:?}",
                boundary.cursor
            ));
        }
        page_sum += boundary.len;
    }
    if sample.entries.len() != total || page_sum != total {
        return Err(format!(
            "{label}: walk entry count {} (pages {page_sum}) != expected {total}",
            sample.entries.len()
        ));
    }
    for (index, path) in paths.iter().enumerate() {
        if sample.entries[index] != oracle.entries[*path].value {
            return Err(format!("{label}: walk entry {index} mismatch at {path}"));
        }
    }
    let mut digester = Digester::new("walk-v1");
    digester.feed_usize(sample.entries.len());
    for entry in &sample.entries {
        digester.feed_value(entry);
    }
    digester.feed_usize(sample.pages.len());
    for boundary in &sample.pages {
        digester.feed_usize(boundary.len);
        digester.feed_value(&boundary.cursor);
    }
    for keys in &sample.page_keys {
        digester.feed_usize(keys.len());
        for key in keys {
            digester.feed_str(key);
        }
    }
    Ok((digester.finish(), expected_pages))
}

struct SnapshotBoundary {
    len: usize,
    next_row: Value,
    agent_revision: Value,
}

struct SnapshotSample {
    ms: f64,
    entries: Vec<Value>,
    pages: Vec<SnapshotBoundary>,
    page_keys: Vec<Vec<String>>,
    first_meta: Value,
}

fn collect_snapshot_sample(db: &Path, pool: &Arc<CatalogDbPool>) -> Result<SnapshotSample, String> {
    let started = Instant::now();
    let mut entries = Vec::new();
    let mut pages = Vec::new();
    let mut page_keys = Vec::new();
    let mut first_meta: Option<Value> = None;
    let mut after_row: Option<i64> = None;
    let mut guard = 0usize;
    loop {
        guard += 1;
        if guard > 10_000 {
            return Err("snapshot page guard exceeded".to_string());
        }
        let args = match after_row {
            Some(after) => json!({"limit": SNAPSHOT_PAGE, "afterRow": after}),
            None => json!({"limit": SNAPSHOT_PAGE}),
        };
        let page = load_wire(db, pool, &args)?;
        let Value::Object(mut obj) = page else {
            return Err("snapshot page is not an object".to_string());
        };
        let keys: Vec<String> = obj.keys().cloned().collect();
        page_keys.push(keys);
        let entries_value = obj
            .remove("entries")
            .ok_or("snapshot page missing entries")?;
        let Value::Array(mut page_entries) = entries_value else {
            return Err("snapshot page entries is not an array".to_string());
        };
        let len = page_entries.len();
        entries.append(&mut page_entries);
        let next_row = obj
            .remove("nextRow")
            .ok_or("snapshot page missing nextRow")?;
        let agent_revision = obj
            .remove("agentRevision")
            .ok_or("snapshot page missing agentRevision")?;
        if first_meta.is_none() {
            obj.insert("agentRevision".to_string(), agent_revision.clone());
            first_meta = Some(Value::Object(obj));
        }
        pages.push(SnapshotBoundary {
            len,
            next_row: next_row.clone(),
            agent_revision,
        });
        match next_row {
            Value::Null => break,
            Value::Number(number) => {
                let row = number
                    .as_i64()
                    .ok_or("snapshot nextRow is not an integer")?;
                if row <= after_row.unwrap_or(0) {
                    return Err(format!("snapshot cursor did not advance: {row}"));
                }
                after_row = Some(row);
            }
            other => return Err(format!("snapshot invalid nextRow: {other}")),
        }
    }
    let ms = elapsed_ms(started)?;
    Ok(SnapshotSample {
        ms,
        entries,
        pages,
        page_keys,
        first_meta: first_meta.ok_or("snapshot produced no pages")?,
    })
}

fn validate_snapshot_sample(
    mut sample: SnapshotSample,
    oracle: &Oracle,
    label: &str,
) -> Result<(String, usize), String> {
    if !(sample.ms.is_finite() && sample.ms > 0.0) {
        return Err(format!("{label}: invalid elapsed time {}", sample.ms));
    }
    let total = oracle.order.len();
    let expected_pages = if total == 0 {
        1
    } else {
        total.div_ceil(SNAPSHOT_PAGE)
    };
    if sample.pages.len() != expected_pages || sample.page_keys.len() != expected_pages {
        return Err(format!(
            "{label}: snapshot page count {} != expected {expected_pages}",
            sample.pages.len()
        ));
    }
    let mut first_keys = vec![
        "version",
        "folders",
        "entries",
        "collections",
        "smartCollections",
        "lastView",
        "lastSelection",
        "updatedAt",
        "agentRevision",
        "nextRow",
    ];
    first_keys.sort_unstable();
    let first_keys: Vec<String> = first_keys.into_iter().map(str::to_string).collect();
    let mut later_keys = vec!["entries", "nextRow", "agentRevision"];
    later_keys.sort_unstable();
    let later_keys: Vec<String> = later_keys.into_iter().map(str::to_string).collect();
    for keys in &mut sample.page_keys {
        keys.sort_unstable();
    }
    let mut page_sum = 0usize;
    for (index, boundary) in sample.pages.iter().enumerate() {
        let expected_keys = if index == 0 { &first_keys } else { &later_keys };
        if &sample.page_keys[index] != expected_keys {
            return Err(format!(
                "{label}: snapshot page {index} keys mismatch: {:?}",
                sample.page_keys[index]
            ));
        }
        let start = index * SNAPSHOT_PAGE;
        let end = ((index + 1) * SNAPSHOT_PAGE).min(total);
        let expected_len = end - start;
        if boundary.len != expected_len {
            return Err(format!(
                "{label}: snapshot page {index} length {} != expected {expected_len}",
                boundary.len
            ));
        }
        let expected_next = if end < total {
            json!(end as i64)
        } else {
            Value::Null
        };
        if boundary.next_row != expected_next {
            return Err(format!(
                "{label}: snapshot page {index} nextRow mismatch: actual {:?}, expected {expected_next:?}",
                boundary.next_row
            ));
        }
        if boundary.agent_revision.as_u64() != Some(oracle.agent_revision) {
            return Err(format!(
                "{label}: snapshot page {index} agentRevision mismatch: {:?}",
                boundary.agent_revision
            ));
        }
        page_sum += boundary.len;
    }
    if sample.entries.len() != total || page_sum != total {
        return Err(format!(
            "{label}: snapshot entry count {} (pages {page_sum}) != expected {total}",
            sample.entries.len()
        ));
    }
    for (index, path) in oracle.order.iter().enumerate() {
        if sample.entries[index] != oracle.entries[path].value {
            return Err(format!(
                "{label}: snapshot entry {index} mismatch at {path}"
            ));
        }
    }
    let expected_meta = oracle.document_meta();
    if sample.first_meta != expected_meta {
        return Err(format!("{label}: snapshot first page metadata mismatch"));
    }
    let mut digester = Digester::new("snapshot-v1");
    digester.feed_value(&sample.first_meta);
    digester.feed_usize(sample.entries.len());
    for entry in &sample.entries {
        digester.feed_value(entry);
    }
    digester.feed_usize(sample.pages.len());
    for boundary in &sample.pages {
        digester.feed_usize(boundary.len);
        digester.feed_value(&boundary.next_row);
        digester.feed_value(&boundary.agent_revision);
    }
    for keys in &sample.page_keys {
        digester.feed_usize(keys.len());
        for key in keys {
            digester.feed_str(key);
        }
    }
    Ok((digester.finish(), expected_pages))
}

fn validate_full_doc(doc: &Value, oracle: &Oracle) -> Result<(), String> {
    if !keys_match(
        doc,
        &[
            "version",
            "folders",
            "entries",
            "collections",
            "smartCollections",
            "lastView",
            "lastSelection",
            "updatedAt",
            "agentRevision",
        ],
    ) {
        return Err("full document keys mismatch".to_string());
    }
    let meta = oracle.document_meta();
    for key in [
        "folders",
        "collections",
        "smartCollections",
        "lastView",
        "lastSelection",
    ] {
        if doc.get(key) != meta.get(key) {
            return Err(format!("full document field {key} mismatch"));
        }
    }
    if doc.get("version").and_then(Value::as_f64) != Some(1.0) {
        return Err("full document version mismatch".to_string());
    }
    if doc.get("updatedAt").and_then(Value::as_i64) != Some(oracle.updated_at) {
        return Err(format!(
            "full document updatedAt mismatch: {:?} != {}",
            doc.get("updatedAt"),
            oracle.updated_at
        ));
    }
    if doc.get("agentRevision").and_then(Value::as_u64) != Some(oracle.agent_revision) {
        return Err(format!(
            "full document agentRevision mismatch: {:?} != {}",
            doc.get("agentRevision"),
            oracle.agent_revision
        ));
    }
    let entries = doc
        .get("entries")
        .and_then(Value::as_array)
        .ok_or("full document entries is not an array")?;
    if entries.len() != oracle.order.len() {
        return Err(format!(
            "full document entry count {} != expected {}",
            entries.len(),
            oracle.order.len()
        ));
    }
    for (index, path) in oracle.order.iter().enumerate() {
        if entries[index] != oracle.entries[path].value {
            return Err(format!("full document entry {index} mismatch at {path}"));
        }
    }
    Ok(())
}

fn timed_single_page(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    query: &Value,
) -> Result<(f64, Value), String> {
    let started = Instant::now();
    let page = query_wire(db, pool, query)?;
    let ms = elapsed_ms(started)?;
    Ok((ms, page))
}

fn validate_query_walk(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    oracle: &Oracle,
    query: &Value,
    label: &str,
) -> Result<(String, usize), String> {
    let sample = collect_walk_sample(db, pool, query)?;
    validate_walk_sample(sample, oracle, query, label)
}

fn validate_query_page_once(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    oracle: &Oracle,
    query: &Value,
    label: &str,
) -> Result<String, String> {
    let page = query_wire(db, pool, query)?;
    validate_single_page(&page, oracle, query, label)
}

fn validate_snapshot_once(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    oracle: &Oracle,
    label: &str,
) -> Result<(String, usize), String> {
    let sample = collect_snapshot_sample(db, pool)?;
    validate_snapshot_sample(sample, oracle, label)
}

fn ensure_fresh_db_path(sqlite_path: &Path) -> Result<(), String> {
    match fs::symlink_metadata(sqlite_path) {
        Ok(md) => {
            if md.file_type().is_symlink() {
                return Err(format!(
                    "refusing symlink database path: {}",
                    sqlite_path.display()
                ));
            }
            if md.is_dir() {
                return Err(format!(
                    "database path is a directory: {}",
                    sqlite_path.display()
                ));
            }
            if md.len() > 0 {
                return Err(format!(
                    "refusing existing non-empty database: {}",
                    sqlite_path.display()
                ));
            }
            Ok(())
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(format!("{}: {error}", sqlite_path.display())),
    }
}

fn schema_master_digest(conn: &Connection) -> Result<String, String> {
    let mut stmt = conn
        .prepare("SELECT type, name, tbl_name, coalesce(sql, '') FROM sqlite_master ORDER BY type, name, tbl_name")
        .map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
            ))
        })
        .map_err(|e| e.to_string())?;
    let mut records = Vec::new();
    for row in rows {
        let (kind, name, table, sql) = row.map_err(|e| e.to_string())?;
        records.push(json!([kind, name, table, sql]));
    }
    Ok(canonical_sha(&json!(records)))
}

fn index_exists(conn: &Connection, name: &str) -> Result<bool, String> {
    let exists: i64 = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='index' AND name=?1)",
            rusqlite::params![name],
            |row| row.get(0),
        )
        .map_err(|e| e.to_string())?;
    Ok(exists != 0)
}

fn trigger_exists(conn: &Connection, name: &str) -> Result<bool, String> {
    let exists: i64 = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?1)",
            rusqlite::params![name],
            |row| row.get(0),
        )
        .map_err(|e| e.to_string())?;
    Ok(exists != 0)
}

fn meta_value(conn: &Connection, key: &str) -> Result<Option<String>, String> {
    conn.query_row(
        "SELECT value FROM meta WHERE key=?1",
        rusqlite::params![key],
        |row| row.get::<_, String>(0),
    )
    .optional()
    .map_err(|e| e.to_string())
}

fn read_meta_string(sqlite_path: &Path, key: &str) -> Result<Option<String>, String> {
    let conn = open_at(sqlite_path)?;
    meta_value(&conn, key)
}

fn read_entry_row(sqlite_path: &Path, path: &str) -> Result<Option<Value>, String> {
    let conn = open_at(sqlite_path)?;
    read_entry_row_with(&conn, path)
}

fn read_entry_row_with(conn: &Connection, path: &str) -> Result<Option<Value>, String> {
    let text: Option<String> = conn
        .query_row(
            "SELECT json FROM entries WHERE path=?1",
            rusqlite::params![path],
            |row| row.get(0),
        )
        .optional()
        .map_err(|e| e.to_string())?;
    match text {
        Some(raw) => serde_json::from_str(&raw)
            .map(Some)
            .map_err(|e| e.to_string()),
        None => Ok(None),
    }
}

fn db_checks(sqlite_path: &Path) -> Result<(String, i64, String), String> {
    let conn = open_at(sqlite_path)?;
    let integrity: String = conn
        .query_row("PRAGMA integrity_check", [], |row| row.get(0))
        .map_err(|e| e.to_string())?;
    let foreign_key_faults: i64 = conn
        .query_row("SELECT count(*) FROM pragma_foreign_key_check", [], |row| {
            row.get(0)
        })
        .map_err(|e| e.to_string())?;
    let journal: String = conn
        .query_row("PRAGMA journal_mode", [], |row| row.get(0))
        .map_err(|e| e.to_string())?;
    Ok((integrity, foreign_key_faults, journal))
}

fn checkpoint_full(sqlite_path: &Path) -> Result<(i64, i64, i64), String> {
    let conn = open_at(sqlite_path)?;
    conn.query_row("PRAGMA wal_checkpoint(FULL)", [], |row| {
        Ok((
            row.get::<_, i64>(0)?,
            row.get::<_, i64>(1)?,
            row.get::<_, i64>(2)?,
        ))
    })
    .map_err(|e| e.to_string())
}

fn checkpoint_truncate(sqlite_path: &Path) -> Result<(i64, i64, i64, u64), String> {
    let wal_bytes_before = file_len(&wal_path(sqlite_path));
    let conn = open_at(sqlite_path)?;
    let journal: String = conn
        .query_row("PRAGMA journal_mode", [], |row| row.get(0))
        .map_err(|e| e.to_string())?;
    if journal != "wal" {
        return Err(format!("TRUNCATE checkpoint journal_mode={journal}"));
    }
    let (busy, log_frames, checkpointed_frames) = conn
        .query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |row| {
            Ok((
                row.get::<_, i64>(0)?,
                row.get::<_, i64>(1)?,
                row.get::<_, i64>(2)?,
            ))
        })
        .map_err(|e| e.to_string())?;
    if busy != 0 {
        return Err(format!("TRUNCATE checkpoint busy: {busy}"));
    }
    if log_frames != checkpointed_frames {
        return Err(format!(
            "TRUNCATE checkpoint did not drain WAL: log={log_frames}, checkpointed={checkpointed_frames}"
        ));
    }
    let wal_len = file_len(&wal_path(sqlite_path));
    if wal_len != 0 {
        return Err(format!(
            "TRUNCATE checkpoint left WAL at {wal_len} bytes instead of 0"
        ));
    }
    Ok((busy, log_frames, checkpointed_frames, wal_bytes_before))
}

fn pragma_i64(conn: &Connection, pragma: &str) -> Result<i64, String> {
    conn.query_row(&format!("PRAGMA {pragma}"), [], |row| row.get(0))
        .map_err(|e| e.to_string())
}

fn wal_frames_for_bytes(wal_bytes: u64, page_size: u64) -> Result<u64, String> {
    if page_size == 0 {
        return Err("page_size must be positive".to_string());
    }
    if wal_bytes == 0 {
        return Ok(0);
    }
    let frame_size = page_size.checked_add(24).ok_or("WAL frame size overflow")?;
    let payload = wal_bytes
        .checked_sub(32)
        .ok_or_else(|| format!("WAL {wal_bytes} bytes is shorter than its header"))?;
    if payload % frame_size != 0 {
        return Err(format!(
            "WAL {wal_bytes} bytes is not aligned to {frame_size}-byte frames"
        ));
    }
    Ok(payload / frame_size)
}

fn pool_cache_is_empty(pool: &CatalogDbPool) -> bool {
    pool.inner
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .is_none()
}

fn pool_cache_path(pool: &CatalogDbPool) -> Option<PathBuf> {
    pool.inner
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .as_ref()
        .map(|cached| cached.path.clone())
}

fn page_count(sqlite_path: &Path) -> Result<i64, String> {
    let conn = open_at(sqlite_path)?;
    conn.query_row("PRAGMA page_count", [], |row| row.get(0))
        .map_err(|e| e.to_string())
}

struct FastPathEvidence {
    meta_schema_version: String,
    film_index_present: bool,
    flag_path_index_present: bool,
    data_version: i64,
    schema_cookie: i64,
    sqlite_master_sha256: String,
}

impl FastPathEvidence {
    fn to_json(&self) -> Value {
        json!({
            "meta_schema_version": self.meta_schema_version,
            "film_index_present": self.film_index_present,
            "flag_path_index_present": self.flag_path_index_present,
            "data_version": self.data_version,
            "schema_cookie": self.schema_cookie,
            "sqlite_master_sha256": self.sqlite_master_sha256,
            "no_ddl_observed": true,
            "no_meta_write_observed": true,
        })
    }
}

fn check_fast_path(
    db: &Path,
    sqlite_path: &Path,
    oracle: &Oracle,
    label: &str,
) -> Result<FastPathEvidence, String> {
    let observer = open_at(sqlite_path)?;
    let data_version_before: i64 = observer
        .query_row("PRAGMA data_version", [], |row| row.get(0))
        .map_err(|e| e.to_string())?;
    let schema_cookie_before: i64 = observer
        .query_row("PRAGMA schema_version", [], |row| row.get(0))
        .map_err(|e| e.to_string())?;
    let master_before = schema_master_digest(&observer)?;
    let meta_schema_version = meta_value(&observer, "schema_version")?
        .ok_or_else(|| format!("{label}: meta schema_version missing"))?;
    if meta_schema_version != SCHEMA_VERSION {
        return Err(format!(
            "{label}: meta schema_version {meta_schema_version} != {SCHEMA_VERSION}"
        ));
    }
    let film_index_present = index_exists(&observer, "entries_film_stock_path")?;
    if !film_index_present {
        return Err(format!("{label}: film stock index missing"));
    }
    let flag_path_index_present = index_exists(&observer, INDEX_NAME)?;
    let fresh_pool = Arc::new(CatalogDbPool::default());
    let page = load_wire(db, &fresh_pool, &json!({"limit": 1}))?;
    validate_load_page_value(&page, oracle, 1, 0, label)?;
    drop(fresh_pool);
    let data_version_after: i64 = observer
        .query_row("PRAGMA data_version", [], |row| row.get(0))
        .map_err(|e| e.to_string())?;
    let schema_cookie_after: i64 = observer
        .query_row("PRAGMA schema_version", [], |row| row.get(0))
        .map_err(|e| e.to_string())?;
    let master_after = schema_master_digest(&observer)?;
    if data_version_before != data_version_after
        || schema_cookie_before != schema_cookie_after
        || master_before != master_after
    {
        return Err(format!(
            "{label}: fast path mutated database: data_version {data_version_before}->{data_version_after}, schema_cookie {schema_cookie_before}->{schema_cookie_after}, sqlite_master {master_before}->{master_after}"
        ));
    }
    Ok(FastPathEvidence {
        meta_schema_version,
        film_index_present,
        flag_path_index_present,
        data_version: data_version_after,
        schema_cookie: schema_cookie_after,
        sqlite_master_sha256: master_after,
    })
}

fn build_insert_batch(
    case: &str,
    spec: &CaseSpec,
    oracle: &Oracle,
    round: usize,
) -> Result<Vec<Value>, String> {
    let labels = ["none", "red", "yellow", "green", "blue", "purple"];
    let films = [None, Some("kodak_portra_400"), Some("kodak_gold_200")];
    let mut batch = Vec::with_capacity(spec.write_batch);
    for j in 0..spec.write_batch {
        let folder = format!("D:\\Synthetic\\{case}\\Inserted\\R{round}");
        let name = format!("New-{round:02}-{j:04}.ARW");
        let path = format!("{folder}\\{name}");
        if oracle.entries.contains_key(&path) {
            return Err(format!("insert fixture collision at {path}"));
        }
        let rank = 1_000_000 + round * 10_000 + j;
        let flag = match j % 6 {
            0 => "pick",
            1 => "reject",
            _ => "none",
        };
        let rating = ((j * 3 + round) % 6) as i64;
        let label = labels[(j + round) % labels.len()];
        let film = films[(j + round) % films.len()];
        let value = entry_value(
            &path,
            &folder,
            &name,
            rank,
            flag,
            rating,
            label,
            j % 4 == 0,
            film,
            format!("Inserted {round}-{j}"),
            format!("insert-batch-{round}"),
        );
        batch.push(value);
    }
    Ok(batch)
}

fn build_update_batch(
    oracle: &Oracle,
    spec: &CaseSpec,
    round: usize,
) -> Result<Vec<Value>, String> {
    let labels = ["none", "red", "yellow", "green", "blue", "purple"];
    let films = [Some("kodak_vision3_50d"), Some("kodak_portra_400"), None];
    let mut batch = Vec::with_capacity(spec.write_batch);
    for j in 0..spec.write_batch {
        let index = round * spec.write_batch + j;
        let path = oracle
            .order
            .get(index)
            .ok_or_else(|| format!("update index {index} out of range"))?;
        let mut value = oracle.entries[path].value.clone();
        let obj = value
            .as_object_mut()
            .ok_or("oracle entry is not an object")?;
        obj.insert("rating".to_string(), json!(((round + j) % 6) as i64));
        obj.insert(
            "label".to_string(),
            json!(labels[(round * 2 + j) % labels.len()]),
        );
        obj.insert(
            "filmStock".to_string(),
            match films[(round + j) % films.len()] {
                Some(stock) => json!(stock),
                None => Value::Null,
            },
        );
        obj.insert("caption".to_string(), json!(format!("update-{round}-{j}")));
        batch.push(value);
    }
    Ok(batch)
}

fn build_flip_batch(oracle: &Oracle, spec: &CaseSpec) -> Result<Vec<Value>, String> {
    let base = 3 * spec.write_batch;
    let mut batch = Vec::with_capacity(spec.write_batch);
    for j in 0..spec.write_batch {
        let index = base + j;
        let path = oracle
            .order
            .get(index)
            .ok_or_else(|| format!("flip index {index} out of range"))?;
        let row = oracle
            .entries
            .get(path)
            .ok_or_else(|| format!("flip path missing: {path}"))?;
        let mut value = row.value.clone();
        let new_flag = if row.flag == "pick" { "none" } else { "pick" };
        value
            .as_object_mut()
            .ok_or("oracle entry is not an object")?
            .insert("flag".to_string(), json!(new_flag));
        batch.push(value);
    }
    Ok(batch)
}

fn check_negative_control(oracle: &Oracle, first_query: &Value) -> Result<Value, String> {
    let expected = oracle.query_page(first_query)?;
    if expected.0.len() < 2 {
        return Err("negative control requires at least two entries".to_string());
    }
    let good = json!({"entries": expected.0.clone(), "nextCursor": expected.1.clone()});
    if check_query_page_against_expected(&good, &expected).is_err() {
        return Err("negative control: good page was rejected".to_string());
    }
    let mut wrong_order_entries = expected.0.clone();
    wrong_order_entries.swap(0, 1);
    let wrong_order = json!({"entries": wrong_order_entries, "nextCursor": expected.1.clone()});
    let wrong_order_rejected = check_query_page_against_expected(&wrong_order, &expected).is_err();
    let mut wrong_content_entries = expected.0.clone();
    wrong_content_entries[0]
        .as_object_mut()
        .ok_or("negative control: expected entry is not an object")?
        .insert("rating".to_string(), json!(99));
    let wrong_content = json!({"entries": wrong_content_entries, "nextCursor": expected.1.clone()});
    let wrong_content_rejected =
        check_query_page_against_expected(&wrong_content, &expected).is_err();
    let wrong_cursor_value = match &expected.1 {
        Some(cursor) => json!(format!("{cursor}-wrong")),
        None => json!("wrong-cursor"),
    };
    let wrong_cursor = json!({"entries": expected.0.clone(), "nextCursor": wrong_cursor_value});
    let wrong_cursor_rejected =
        check_query_page_against_expected(&wrong_cursor, &expected).is_err();
    if !(wrong_order_rejected && wrong_content_rejected && wrong_cursor_rejected) {
        return Err(format!(
            "negative control failed: order={wrong_order_rejected}, content={wrong_content_rejected}, cursor={wrong_cursor_rejected}"
        ));
    }
    Ok(json!({
        "injected": true,
        "description": "in-memory tampered query pages must fail the independent truth checker",
        "wrong_order_rejected": wrong_order_rejected,
        "wrong_content_rejected": wrong_content_rejected,
        "wrong_cursor_rejected": wrong_cursor_rejected,
    }))
}

fn check_metric_values(metrics: &Value) -> Result<(), String> {
    let obj = metrics.as_object().ok_or("metrics is not an object")?;
    for key in [
        "first_seen",
        "first",
        "deep",
        "walk",
        "snapshot",
        "control",
        "insert",
        "update",
        "flip",
        "db_bytes",
        "wal_bytes",
        "wal_flip_bytes",
    ] {
        let array = obj
            .get(key)
            .and_then(Value::as_array)
            .ok_or_else(|| format!("metric {key} is not an array"))?;
        let expected_len = match key {
            "first_seen" | "db_bytes" | "wal_bytes" | "wal_flip_bytes" => 1,
            "first" | "deep" | "walk" | "snapshot" | "control" | "insert" | "update" | "flip" => 3,
            _ => 0,
        };
        if expected_len > 0 && array.len() != expected_len {
            return Err(format!(
                "metric {key} has length {}, expected {expected_len}",
                array.len()
            ));
        }
        for value in array {
            let number = value
                .as_f64()
                .ok_or_else(|| format!("metric {key} contains a non-number"))?;
            if !(number.is_finite() && number > 0.0) {
                return Err(format!("metric {key} contains non-positive value {number}"));
            }
        }
    }
    Ok(())
}

pub(crate) fn run(db: &Path, b: bool, case: &str) -> Result<Value, String> {
    let spec = case_spec(case)?;
    if rusqlite::version() != EXPECTED_SQLITE_VERSION {
        return Err(format!(
            "unexpected SQLite version {} (expected {EXPECTED_SQLITE_VERSION})",
            rusqlite::version()
        ));
    }
    let sqlite_path = db.to_path_buf();
    ensure_fresh_db_path(&sqlite_path)?;
    let fixture = build_fixture(case, &spec)?;
    let Fixture {
        catalog,
        mut oracle,
        initial_rows,
        initial_picks,
        pick_keys,
    } = fixture;
    let deep_index = ((pick_keys.len() * 3 / 4) / PICK_PAGE) * PICK_PAGE;
    if deep_index < PICK_PAGE {
        return Err(format!(
            "case {case}: cannot place deep page at 75% of {} picks",
            pick_keys.len()
        ));
    }
    let deep_cursor = pick_keys[deep_index - 1].clone();
    let first_query = json!({"flag": "pick", "limit": PICK_PAGE});
    let deep_query = json!({"flag": "pick", "limit": PICK_PAGE, "after": deep_cursor});
    let control_query = json!({"folder": "D:\\", "ratingMin": 3, "limit": PICK_PAGE});
    let pool = Arc::new(CatalogDbPool::default());

    catalog_db_save(db, &pool, catalog)?;

    let fast_before = check_fast_path(db, &sqlite_path, &oracle, "old-v3 fast path before index")?;
    let (busy0, log0, checkpoint0, wal_before0) = checkpoint_truncate(&sqlite_path)?;
    let setup_before = json!({
        "mode": "TRUNCATE",
        "busy": busy0,
        "log_frames": log0,
        "checkpointed_frames": checkpoint0,
        "wal_bytes_before": wal_before0,
        "wal_bytes_after": 0,
    });
    let before_bytes = file_len(&sqlite_path);
    let before_pages = page_count(&sqlite_path)?;
    let mut index_build = Value::Null;
    let setup_after: Value;
    if b {
        let started = Instant::now();
        pool.with_conn(&sqlite_path, |conn| -> Result<(), String> {
            conn.execute(ADD_INDEX, []).map_err(|e| e.to_string())?;
            Ok(())
        })?;
        let ms = elapsed_ms(started)?;
        let index_wal_bytes = file_len(&wal_path(&sqlite_path));
        if index_wal_bytes == 0 {
            return Err("index build left WAL at 0 bytes before truncate".to_string());
        }
        let (busy1, log1, checkpoint1, wal_before1) = checkpoint_truncate(&sqlite_path)?;
        setup_after = json!({
            "mode": "TRUNCATE",
            "busy": busy1,
            "log_frames": log1,
            "checkpointed_frames": checkpoint1,
            "wal_bytes_before": wal_before1,
            "wal_bytes_after": 0,
        });
        let after_bytes = file_len(&sqlite_path);
        let after_pages = page_count(&sqlite_path)?;
        if after_bytes <= before_bytes || after_pages <= before_pages {
            return Err(format!(
                "index build did not grow database: bytes {before_bytes}->{after_bytes}, pages {before_pages}->{after_pages}"
            ));
        }
        index_build = json!({
            "stmt": ADD_INDEX,
            "ms": ms,
            "space_bytes": after_bytes - before_bytes,
            "db_bytes_before": before_bytes,
            "db_bytes_after": after_bytes,
            "pages_before": before_pages,
            "pages_after": after_pages,
            "page_delta": after_pages - before_pages,
            "wal_bytes": index_wal_bytes,
            "wal_bytes_after_truncate": 0,
            "wal_checkpoint_before": {"mode": "TRUNCATE", "busy": busy0, "log_frames": log0, "checkpointed_frames": checkpoint0, "wal_bytes_before": wal_before0},
            "wal_checkpoint_after": {"mode": "TRUNCATE", "busy": busy1, "log_frames": log1, "checkpointed_frames": checkpoint1, "wal_bytes_before": wal_before1},
        });
    } else {
        let (busy1, log1, checkpoint1, wal_before1) = checkpoint_truncate(&sqlite_path)?;
        setup_after = json!({
            "mode": "TRUNCATE",
            "busy": busy1,
            "log_frames": log1,
            "checkpointed_frames": checkpoint1,
            "wal_bytes_before": wal_before1,
            "wal_bytes_after": 0,
        });
    }
    let index_present = {
        let conn = open_at(&sqlite_path)?;
        index_exists(&conn, INDEX_NAME)?
    };
    if index_present != b {
        return Err(format!(
            "index presence mismatch after setup: present={index_present}, arm=B({b})"
        ));
    }
    let fast_after = check_fast_path(db, &sqlite_path, &oracle, "old-v3 fast path after index")?;

    let negative_control = check_negative_control(&oracle, &first_query)?;

    let mut first_seen_ms = Vec::new();
    let (ms, page) = timed_single_page(db, &pool, &first_query)?;
    let first_digest = validate_single_page(&page, &oracle, &first_query, "first_seen")?;
    first_seen_ms.push(ms);

    // Warm each measured operation once in full and validate it before the
    // three steady rounds (F2).
    let warm_first_page = query_wire(db, &pool, &first_query)?;
    let warm_first_digest =
        validate_single_page(&warm_first_page, &oracle, &first_query, "warmup first")?;
    if warm_first_digest != first_digest {
        return Err("warmup first page digest differs from first_seen".to_string());
    }
    let warm_deep_page = query_wire(db, &pool, &deep_query)?;
    let warm_deep_digest =
        validate_single_page(&warm_deep_page, &oracle, &deep_query, "warmup deep")?;
    let warm_walk_sample = collect_walk_sample(db, &pool, &first_query)?;
    let (warm_walk_digest, warm_walk_pages) =
        validate_walk_sample(warm_walk_sample, &oracle, &first_query, "warmup walk")?;
    let warm_snapshot_sample = collect_snapshot_sample(db, &pool)?;
    let (warm_snapshot_digest, warm_snapshot_pages) =
        validate_snapshot_sample(warm_snapshot_sample, &oracle, "warmup snapshot")?;
    let warm_control_page = query_wire(db, &pool, &control_query)?;
    let warm_control_digest = validate_single_page(
        &warm_control_page,
        &oracle,
        &control_query,
        "warmup control",
    )?;

    let mut first_ms = Vec::new();
    let mut deep_ms = Vec::new();
    let mut walk_ms = Vec::new();
    let mut snapshot_ms = Vec::new();
    let mut control_ms = Vec::new();
    let mut deep_digest: Option<String> = Some(warm_deep_digest);
    let mut walk_digest: Option<String> = Some(warm_walk_digest);
    let mut walk_pages: Option<usize> = Some(warm_walk_pages);
    let mut snapshot_digest: Option<String> = Some(warm_snapshot_digest);
    let mut snapshot_pages: Option<usize> = Some(warm_snapshot_pages);
    let mut control_digest: Option<String> = Some(warm_control_digest);
    for round in 0..3 {
        let (ms, page) = timed_single_page(db, &pool, &first_query)?;
        let digest =
            validate_single_page(&page, &oracle, &first_query, &format!("first[{round}]"))?;
        if digest != first_digest {
            return Err(format!("first[{round}] digest differs from first_seen"));
        }
        first_ms.push(ms);

        let (ms, page) = timed_single_page(db, &pool, &deep_query)?;
        let digest = validate_single_page(&page, &oracle, &deep_query, &format!("deep[{round}]"))?;
        match &deep_digest {
            Some(existing) if *existing != digest => {
                return Err(format!("deep[{round}] digest changed between rounds"));
            }
            None => deep_digest = Some(digest),
            _ => {}
        }
        deep_ms.push(ms);

        let sample = collect_walk_sample(db, &pool, &first_query)?;
        let sample_ms = sample.ms;
        let (digest, pages) =
            validate_walk_sample(sample, &oracle, &first_query, &format!("walk[{round}]"))?;
        match &walk_digest {
            Some(existing) if *existing != digest => {
                return Err(format!("walk[{round}] digest changed between rounds"));
            }
            None => {
                walk_digest = Some(digest);
                walk_pages = Some(pages);
            }
            _ => {}
        }
        if walk_pages != Some(pages) {
            return Err(format!("walk[{round}] page count changed between rounds"));
        }
        walk_ms.push(sample_ms);

        let sample = collect_snapshot_sample(db, &pool)?;
        let sample_ms = sample.ms;
        let (digest, pages) =
            validate_snapshot_sample(sample, &oracle, &format!("snapshot[{round}]"))?;
        match &snapshot_digest {
            Some(existing) if *existing != digest => {
                return Err(format!("snapshot[{round}] digest changed between rounds"));
            }
            None => {
                snapshot_digest = Some(digest);
                snapshot_pages = Some(pages);
            }
            _ => {}
        }
        if snapshot_pages != Some(pages) {
            return Err(format!(
                "snapshot[{round}] page count changed between rounds"
            ));
        }
        snapshot_ms.push(sample_ms);

        let (ms, page) = timed_single_page(db, &pool, &control_query)?;
        let digest =
            validate_single_page(&page, &oracle, &control_query, &format!("control[{round}]"))?;
        match &control_digest {
            Some(existing) if *existing != digest => {
                return Err(format!("control[{round}] digest changed between rounds"));
            }
            None => control_digest = Some(digest),
            _ => {}
        }
        control_ms.push(ms);
    }

    let first_plan = explain(db, &pool, &first_query)?;
    let deep_plan = explain(db, &pool, &deep_query)?;
    let control_plan = explain(db, &pool, &control_query)?;
    let first_plan_uses_index = first_plan.iter().any(|line| line.contains(INDEX_NAME));
    let deep_plan_uses_index = deep_plan.iter().any(|line| line.contains(INDEX_NAME));
    let control_plan_uses_index = control_plan.iter().any(|line| line.contains(INDEX_NAME));

    // Isolate the timed write phase from database creation, index build and
    // read-phase state with a verified TRUNCATE checkpoint (F1).
    let (writes_busy, writes_log, writes_checkpoint, writes_wal_before) =
        checkpoint_truncate(&sqlite_path)?;
    let writes_wal_after = file_len(&wal_path(&sqlite_path));
    if writes_wal_after != 0 {
        return Err(format!(
            "write phase started with non-empty WAL: {writes_wal_after} bytes"
        ));
    }
    let write_phase_checkpoint = json!({
        "mode": "TRUNCATE",
        "busy": writes_busy,
        "log_frames": writes_log,
        "checkpointed_frames": writes_checkpoint,
        "wal_bytes_before": writes_wal_before,
        "wal_bytes_after": writes_wal_after,
    });

    // Write metrics: real production upserts in three batches per operation.
    let mut revision: u64 = 0;
    let mut next_updated_at = INITIAL_UPDATED_AT;
    let mut insert_ms = Vec::new();
    let mut update_ms = Vec::new();
    let mut flip_ms = Vec::new();

    for round in 0..3 {
        let batch = build_insert_batch(case, &spec, &oracle, round)?;
        let oracle_batch = batch.clone();
        next_updated_at += 1;
        let started = Instant::now();
        catalog_db_upsert_entries(db, &pool, batch, next_updated_at, Some(revision))?;
        let ms = elapsed_ms(started)?;
        oracle.apply_upserts(&oracle_batch, next_updated_at)?;
        insert_ms.push(ms);
        validate_query_walk(
            db,
            &pool,
            &oracle,
            &first_query,
            &format!("insert[{round}]"),
        )?;
    }

    for round in 0..3 {
        let batch = build_update_batch(&oracle, &spec, round)?;
        let oracle_batch = batch.clone();
        next_updated_at += 1;
        let started = Instant::now();
        catalog_db_upsert_entries(db, &pool, batch, next_updated_at, Some(revision))?;
        let ms = elapsed_ms(started)?;
        oracle.apply_upserts(&oracle_batch, next_updated_at)?;
        update_ms.push(ms);
        validate_query_page_once(
            db,
            &pool,
            &oracle,
            &control_query,
            &format!("update[{round}] control"),
        )?;
    }

    for round in 0..3 {
        let batch = build_flip_batch(&oracle, &spec)?;
        let oracle_batch = batch.clone();
        next_updated_at += 1;
        let started = Instant::now();
        catalog_db_upsert_entries(db, &pool, batch, next_updated_at, Some(revision))?;
        let ms = elapsed_ms(started)?;
        oracle.apply_upserts(&oracle_batch, next_updated_at)?;
        flip_ms.push(ms);
        validate_query_walk(db, &pool, &oracle, &first_query, &format!("flip[{round}]"))?;
    }

    validate_snapshot_once(db, &pool, &oracle, "post-write snapshot")?;
    validate_query_page_once(db, &pool, &oracle, &control_query, "post-write control")?;

    let (busy_space, log_space, checkpoint_space) = checkpoint_full(&sqlite_path)?;
    if busy_space != 0 {
        return Err(format!("space checkpoint busy: {busy_space}"));
    }
    let db_len = fs::metadata(&sqlite_path)
        .map_err(|e| format!("{}: {e}", sqlite_path.display()))?
        .len();
    let wal = wal_path(&sqlite_path);
    let wal_len = fs::metadata(&wal)
        .map_err(|e| format!("{}: {e}", wal.display()))?
        .len();
    if db_len == 0 || wal_len == 0 {
        return Err(format!(
            "space metric must be positive: db_bytes={db_len}, wal_bytes={wal_len}"
        ));
    }

    // Untimed independent WAL traffic diagnostic: truncate, disable only the
    // pool connection's auto-checkpoint, apply one production flag-flip batch
    // and restore the original rows through a second production batch, then
    // verify FULL frames, restored values/meta and restored pragma (F1).
    let flip_start = 3 * spec.write_batch;
    let flip_end = 4 * spec.write_batch;
    let diag_paths: Vec<String> = oracle
        .order
        .get(flip_start..flip_end)
        .ok_or("wal flip diagnostic range out of bounds")?
        .to_vec();
    let mut diag_original_rows: Vec<(String, Value)> = Vec::with_capacity(diag_paths.len());
    let mut diag_flip_batch: Vec<Value> = Vec::with_capacity(diag_paths.len());
    let mut diag_restore_batch: Vec<Value> = Vec::with_capacity(diag_paths.len());
    for path in &diag_paths {
        let row = oracle
            .entries
            .get(path)
            .ok_or_else(|| format!("wal flip path missing: {path}"))?;
        let original = row.value.clone();
        let mut toggled = original.clone();
        let new_flag = if row.flag == "pick" { "none" } else { "pick" };
        toggled
            .as_object_mut()
            .ok_or("wal flip entry is not an object")?
            .insert("flag".to_string(), json!(new_flag));
        diag_original_rows.push((path.clone(), original.clone()));
        diag_flip_batch.push(toggled);
        diag_restore_batch.push(original);
    }
    let (diag_trunc_busy, diag_trunc_log, diag_trunc_cp, diag_trunc_wal_before) =
        checkpoint_truncate(&sqlite_path)?;
    let wal_flip_start_len = file_len(&wal_path(&sqlite_path));
    if wal_flip_start_len != 0 {
        return Err(format!(
            "wal flip diagnostic started with WAL {wal_flip_start_len} bytes"
        ));
    }
    let original_autocheckpoint = pool.with_conn(&sqlite_path, |conn| -> Result<i64, String> {
        let original = pragma_i64(conn, "wal_autocheckpoint")?;
        conn.pragma_update(None, "wal_autocheckpoint", 0)
            .map_err(|e| e.to_string())?;
        let current = pragma_i64(conn, "wal_autocheckpoint")?;
        if current != 0 {
            return Err(format!("failed to disable wal_autocheckpoint: {current}"));
        }
        Ok(original)
    })?;
    if original_autocheckpoint <= 0 {
        return Err(format!(
            "unexpected original wal_autocheckpoint: {original_autocheckpoint}"
        ));
    }
    let diag_flip_ts = oracle.updated_at + 1_000_000;
    catalog_db_upsert_entries(db, &pool, diag_flip_batch, diag_flip_ts, Some(revision))?;
    catalog_db_upsert_entries(
        db,
        &pool,
        diag_restore_batch,
        oracle.updated_at,
        Some(revision),
    )?;
    let wal_flip_len = file_len(&wal_path(&sqlite_path));
    if wal_flip_len == 0 {
        return Err("wal flip diagnostic produced an empty WAL".to_string());
    }
    let (diag_full_busy, diag_full_log, diag_full_cp) = checkpoint_full(&sqlite_path)?;
    if diag_full_busy != 0 || diag_full_log != diag_full_cp {
        return Err(format!(
            "wal flip FULL checkpoint inconsistent: busy={diag_full_busy}, log={diag_full_log}, checkpointed={diag_full_cp}"
        ));
    }
    let wal_flip_len_after_full = file_len(&wal_path(&sqlite_path));
    if wal_flip_len_after_full != wal_flip_len {
        return Err(format!(
            "FULL checkpoint changed retained WAL length: {wal_flip_len} -> {wal_flip_len_after_full}"
        ));
    }
    let diag_page_size = {
        let conn = open_at(&sqlite_path)?;
        pragma_i64(&conn, "page_size")? as u64
    };
    let diag_frames_from_bytes = wal_frames_for_bytes(wal_flip_len, diag_page_size)?;
    if diag_frames_from_bytes == 0 || diag_full_log as u64 != diag_frames_from_bytes {
        return Err(format!(
            "FULL checkpoint frames {diag_full_log} != frames from {wal_flip_len} WAL bytes / page {diag_page_size} = {diag_frames_from_bytes}"
        ));
    }
    let (diag_pragma_during, diag_pragma_restored, diag_meta_updated, diag_readback) = pool
        .with_conn(
            &sqlite_path,
            |conn| -> Result<(i64, i64, Option<String>, Vec<Value>), String> {
                let during = pragma_i64(conn, "wal_autocheckpoint")?;
                let meta_updated = meta_value(conn, "updatedAt")?;
                let mut rows = Vec::with_capacity(diag_original_rows.len());
                for (path, _) in &diag_original_rows {
                    let row = read_entry_row_with(conn, path)?
                        .ok_or_else(|| format!("wal flip row missing: {path}"))?;
                    rows.push(row);
                }
                conn.pragma_update(None, "wal_autocheckpoint", original_autocheckpoint)
                    .map_err(|e| e.to_string())?;
                let restored = pragma_i64(conn, "wal_autocheckpoint")?;
                Ok((during, restored, meta_updated, rows))
            },
        )?;
    let diag_pragma_disabled = diag_pragma_during == 0;
    let diag_pragma_restored_ok = diag_pragma_restored == original_autocheckpoint;
    let diag_expected_updated = oracle.updated_at.to_string();
    let diag_meta_restored = diag_meta_updated.as_deref() == Some(diag_expected_updated.as_str());
    let mut diag_rows_restored = diag_readback.len() == diag_original_rows.len();
    if diag_rows_restored {
        for ((_, original), actual) in diag_original_rows.iter().zip(diag_readback.iter()) {
            if original != actual {
                diag_rows_restored = false;
                break;
            }
        }
    }
    if !(diag_pragma_disabled
        && diag_pragma_restored_ok
        && diag_meta_restored
        && diag_rows_restored)
    {
        return Err(format!(
            "wal flip diagnostic restoration failed: pragma_disabled={diag_pragma_disabled}, pragma_restored={diag_pragma_restored_ok}, meta_restored={diag_meta_restored}, rows_restored={diag_rows_restored}"
        ));
    }
    let wal_flip_bytes = vec![wal_flip_len];

    // Reopen with a fresh pool on the same database path.
    let fresh_pool = Arc::new(CatalogDbPool::default());
    let reopen_page = load_wire(db, &fresh_pool, &json!({"limit": SNAPSHOT_PAGE}))?;
    validate_load_page_value(&reopen_page, &oracle, SNAPSHOT_PAGE, 0, "reopen load")?;
    let reopen_query = query_wire(db, &fresh_pool, &first_query)?;
    validate_single_page(&reopen_query, &oracle, &first_query, "reopen query")?;
    drop(fresh_pool);

    // Real transaction mid-error rollback using a temporary SQLite trigger.
    let rollback_path = oracle
        .order
        .first()
        .cloned()
        .ok_or("oracle order is empty")?;
    let rollback_original = oracle.entries[&rollback_path].value.clone();
    let mut rollback_entry = rollback_original.clone();
    let rollback_old_rating = oracle.entries[&rollback_path].rating;
    rollback_entry
        .as_object_mut()
        .ok_or("rollback entry is not an object")?
        .insert(
            "rating".to_string(),
            json!(if rollback_old_rating == 5 { 4 } else { 5 }),
        );
    let rollback_batch = vec![rollback_entry];
    let trigger_name = "probe_abort_meta";
    let (rollback_result, rollback_cache_empty_after_error) = {
        let ctl = open_at(&sqlite_path)?;
        ctl.execute_batch(
            "CREATE TRIGGER probe_abort_meta BEFORE UPDATE ON meta WHEN NEW.key='updatedAt' BEGIN SELECT RAISE(ABORT, 'probe injected mid-transaction failure'); END;",
        )
        .map_err(|e| e.to_string())?;
        next_updated_at += 1;
        let failed_ts = next_updated_at;
        let result =
            catalog_db_upsert_entries(db, &pool, rollback_batch.clone(), failed_ts, Some(revision));
        let cache_empty = pool_cache_is_empty(&pool);
        ctl.execute_batch("DROP TRIGGER probe_abort_meta")
            .map_err(|e| e.to_string())?;
        let trigger_left = trigger_exists(&ctl, trigger_name)?;
        if trigger_left {
            return Err("rollback trigger was not removed".to_string());
        }
        (result, cache_empty)
    };
    let rollback_error = match rollback_result {
        Ok(()) => return Err("injected mid-transaction rollback write succeeded".to_string()),
        Err(error) => error,
    };
    if !rollback_error.contains("probe injected mid-transaction failure") {
        return Err(format!(
            "injected mid-transaction rollback unexpected error: {rollback_error}"
        ));
    }
    if !rollback_cache_empty_after_error {
        return Err("rollback error did not evict the cached pool connection".to_string());
    }
    let after_rollback = read_entry_row(&sqlite_path, &rollback_path)?
        .ok_or_else(|| format!("rollback row missing: {rollback_path}"))?;
    if after_rollback != rollback_original {
        return Err("rollback row changed after mid-transaction error".to_string());
    }
    let expected_updated = oracle.updated_at.to_string();
    if read_meta_string(&sqlite_path, "updatedAt")?.as_deref() != Some(expected_updated.as_str()) {
        return Err("rollback meta updatedAt changed after mid-transaction error".to_string());
    }
    let (rollback_integrity, rollback_fk, _) = db_checks(&sqlite_path)?;
    if rollback_integrity != "ok" || rollback_fk != 0 {
        return Err(format!(
            "rollback database check failed: integrity={rollback_integrity}, fk={rollback_fk}"
        ));
    }
    next_updated_at += 1;
    catalog_db_upsert_entries(
        db,
        &pool,
        rollback_batch.clone(),
        next_updated_at,
        Some(revision),
    )?;
    let rollback_cache_reopened_after_retry = pool_cache_path(&pool) == Some(sqlite_path.clone());
    if !rollback_cache_reopened_after_retry {
        return Err("rollback retry did not reopen and cache the pool connection".to_string());
    }
    oracle.apply_upserts(&rollback_batch, next_updated_at)?;
    validate_query_page_once(db, &pool, &oracle, &control_query, "rollback retry control")?;

    // Real WAL snapshot isolation across two connections.
    let snapshot_path = oracle
        .order
        .last()
        .cloned()
        .ok_or("oracle order is empty")?;
    let snapshot_original = oracle.entries[&snapshot_path].value.clone();
    let snapshot_old_flag = oracle.entries[&snapshot_path].flag.clone();
    let snapshot_new_flag = if snapshot_old_flag == "pick" {
        "none"
    } else {
        "pick"
    };
    let mut snapshot_entry = snapshot_original.clone();
    snapshot_entry
        .as_object_mut()
        .ok_or("snapshot entry is not an object")?
        .insert("flag".to_string(), json!(snapshot_new_flag));
    let snapshot_batch = vec![snapshot_entry];
    let reader = open_at(&sqlite_path)?;
    reader.execute_batch("BEGIN;").map_err(|e| e.to_string())?;
    let reader_updated_before = meta_value(&reader, "updatedAt")?;
    let reader_rev_before = super::projects::revision(&reader)?;
    let reader_row_before: Option<String> = reader
        .query_row(
            "SELECT json FROM entries WHERE path=?1",
            rusqlite::params![&snapshot_path],
            |row| row.get(0),
        )
        .optional()
        .map_err(|e| e.to_string())?;
    next_updated_at += 1;
    catalog_db_upsert_entries(
        db,
        &pool,
        snapshot_batch.clone(),
        next_updated_at,
        Some(revision),
    )?;
    oracle.apply_upserts(&snapshot_batch, next_updated_at)?;
    let reader_updated_during = meta_value(&reader, "updatedAt")?;
    let reader_rev_during = super::projects::revision(&reader)?;
    let reader_row_during: Option<String> = reader
        .query_row(
            "SELECT json FROM entries WHERE path=?1",
            rusqlite::params![&snapshot_path],
            |row| row.get(0),
        )
        .optional()
        .map_err(|e| e.to_string())?;
    if reader_updated_before != reader_updated_during
        || reader_rev_before != reader_rev_during
        || reader_row_before != reader_row_during
    {
        return Err("WAL snapshot isolation failed for reader transaction".to_string());
    }
    reader.execute_batch("COMMIT;").map_err(|e| e.to_string())?;
    drop(reader);
    let expected_updated = oracle.updated_at.to_string();
    if read_meta_string(&sqlite_path, "updatedAt")?.as_deref() != Some(expected_updated.as_str()) {
        return Err("new read did not see committed updatedAt".to_string());
    }

    // Version bump across load pages and stale revision rejection.
    let ctl = open_at(&sqlite_path)?;
    put_meta(&ctl, "agentRevision", json!(1))?;
    drop(ctl);
    oracle.agent_revision = 1;
    let version_page_1 = load_wire(db, &pool, &json!({"limit": 1}))?;
    validate_load_page_value(&version_page_1, &oracle, 1, 0, "version page rev 1")?;
    let rev_before = version_page_1
        .get("agentRevision")
        .and_then(Value::as_u64)
        .ok_or("version page missing agentRevision")?;
    let ctl = open_at(&sqlite_path)?;
    put_meta(&ctl, "agentRevision", json!(2))?;
    drop(ctl);
    oracle.agent_revision = 2;
    revision = 2;
    let version_page_2 = load_wire(db, &pool, &json!({"limit": 1}))?;
    validate_load_page_value(&version_page_2, &oracle, 1, 0, "version page rev 2")?;
    let rev_after = version_page_2
        .get("agentRevision")
        .and_then(Value::as_u64)
        .ok_or("version page missing agentRevision")?;
    if rev_before != 1 || rev_after != 2 {
        return Err(format!(
            "version page revisions unexpected: before={rev_before}, after={rev_after}"
        ));
    }
    let version_path = oracle
        .order
        .get(2)
        .cloned()
        .ok_or("version test path missing")?;
    let version_original = oracle.entries[&version_path].value.clone();
    let version_original_rating = oracle.entries[&version_path].rating;
    let mut version_entry = version_original.clone();
    version_entry
        .as_object_mut()
        .ok_or("version entry is not an object")?
        .insert(
            "rating".to_string(),
            json!(if version_original_rating == 0 { 1 } else { 0 }),
        );
    let version_batch = vec![version_entry];
    next_updated_at += 1;
    let stale_result =
        catalog_db_upsert_entries(db, &pool, version_batch.clone(), next_updated_at, Some(1));
    let stale_error = match stale_result {
        Ok(()) => return Err("stale revision write succeeded".to_string()),
        Err(error) => error,
    };
    if !stale_error.contains("Agent changed the library") {
        return Err(format!("stale revision unexpected error: {stale_error}"));
    }
    let after_stale = read_entry_row(&sqlite_path, &version_path)?
        .ok_or_else(|| format!("version row missing: {version_path}"))?;
    if after_stale != version_original {
        return Err("stale revision write modified the row".to_string());
    }
    next_updated_at += 1;
    catalog_db_upsert_entries(
        db,
        &pool,
        version_batch.clone(),
        next_updated_at,
        Some(revision),
    )?;
    oracle.apply_upserts(&version_batch, next_updated_at)?;
    validate_query_page_once(db, &pool, &oracle, &control_query, "version retry control")?;

    // Real dual-connection WAL lock, busy timeout and rollback.
    let lock_path = oracle
        .order
        .get(1)
        .cloned()
        .ok_or("lock test path missing")?;
    let lock_original = oracle.entries[&lock_path].value.clone();
    let lock_old_flag = oracle.entries[&lock_path].flag.clone();
    let lock_new_flag = if lock_old_flag == "pick" {
        "none"
    } else {
        "pick"
    };
    let mut lock_entry = lock_original.clone();
    lock_entry
        .as_object_mut()
        .ok_or("lock entry is not an object")?
        .insert("flag".to_string(), json!(lock_new_flag));
    let lock_batch = vec![lock_entry];
    let blocker = open_at(&sqlite_path)?;
    let lock_reader = open_at(&sqlite_path)?;
    blocker
        .execute_batch("BEGIN IMMEDIATE;")
        .map_err(|e| e.to_string())?;
    let temp_updated_at = (oracle.updated_at + 777).to_string();
    blocker
        .execute(
            "UPDATE meta SET value=?1 WHERE key='updatedAt'",
            rusqlite::params![temp_updated_at],
        )
        .map_err(|e| e.to_string())?;
    let blocker_updated = meta_value(&blocker, "updatedAt")?;
    let reader_updated = meta_value(&lock_reader, "updatedAt")?;
    let committed_updated = oracle.updated_at.to_string();
    if blocker_updated.as_deref() != Some(temp_updated_at.as_str())
        || reader_updated.as_deref() != Some(committed_updated.as_str())
    {
        return Err(format!(
            "lock visibility mismatch: blocker={blocker_updated:?}, reader={reader_updated:?}"
        ));
    }
    let pool_read = load_wire(db, &pool, &json!({"limit": 1}))?;
    validate_load_page_value(&pool_read, &oracle, 1, 0, "lock reader load")?;
    let lock_pick_page = query_wire(db, &pool, &first_query)?;
    validate_single_page(&lock_pick_page, &oracle, &first_query, "lock reader pick")?;
    next_updated_at += 1;
    let lock_started = Instant::now();
    let lock_result = catalog_db_upsert_entries(
        db,
        &pool,
        lock_batch.clone(),
        next_updated_at,
        Some(revision),
    );
    let lock_cache_empty_after_error = pool_cache_is_empty(&pool);
    let lock_wait_ms = lock_started.elapsed().as_millis();
    let lock_error = match lock_result {
        Ok(()) => {
            return Err("locked write succeeded while another writer held the lock".to_string());
        }
        Err(error) => error,
    };
    let lock_error_lower = lock_error.to_lowercase();
    if !(lock_error_lower.contains("locked") || lock_error_lower.contains("busy")) {
        return Err(format!("locked write unexpected error: {lock_error}"));
    }
    if !lock_cache_empty_after_error {
        return Err("lock error did not evict the cached pool connection".to_string());
    }
    let lock_failed_before_busy_timeout = lock_wait_ms < 1_000;
    let during_lock = read_entry_row_with(&lock_reader, &lock_path)?
        .ok_or_else(|| format!("lock row missing: {lock_path}"))?;
    if during_lock != lock_original {
        return Err("blocked write modified the row before rollback".to_string());
    }
    blocker
        .execute_batch("ROLLBACK;")
        .map_err(|e| e.to_string())?;
    drop(blocker);
    drop(lock_reader);
    if read_meta_string(&sqlite_path, "updatedAt")?.as_deref() != Some(committed_updated.as_str()) {
        return Err("blocker rollback did not restore updatedAt".to_string());
    }
    next_updated_at += 1;
    catalog_db_upsert_entries(
        db,
        &pool,
        lock_batch.clone(),
        next_updated_at,
        Some(revision),
    )?;
    let lock_cache_reopened_after_retry = pool_cache_path(&pool) == Some(sqlite_path.clone());
    if !lock_cache_reopened_after_retry {
        return Err("lock retry did not reopen and cache the pool connection".to_string());
    }
    oracle.apply_upserts(&lock_batch, next_updated_at)?;
    validate_query_walk(db, &pool, &oracle, &first_query, "lock retry walk")?;

    // Index drop/restore on B; A must have no such index.
    let index_revert = if b {
        let before_walk = validate_query_walk(db, &pool, &oracle, &first_query, "index before")?;
        pool.with_conn(&sqlite_path, |conn| -> Result<(), String> {
            conn.execute(DROP_INDEX, []).map_err(|e| e.to_string())?;
            Ok(())
        })?;
        let dropped_present = {
            let conn = open_at(&sqlite_path)?;
            index_exists(&conn, INDEX_NAME)?
        };
        if dropped_present {
            return Err("DROP INDEX left entries_flag_path present".to_string());
        }
        let dropped_walk = validate_query_walk(db, &pool, &oracle, &first_query, "index dropped")?;
        if dropped_walk != before_walk {
            return Err("query truth changed after dropping entries_flag_path".to_string());
        }
        let (drop_integrity, drop_fk, drop_journal) = db_checks(&sqlite_path)?;
        if drop_integrity != "ok" || drop_fk != 0 || drop_journal != "wal" {
            return Err(format!(
                "database check after DROP INDEX failed: integrity={drop_integrity}, fk={drop_fk}, journal={drop_journal}"
            ));
        }
        let dropped_deep_plan = explain(db, &pool, &deep_query)?;
        let dropped_plan_uses_index = dropped_deep_plan
            .iter()
            .any(|line| line.contains(INDEX_NAME));
        if dropped_plan_uses_index {
            return Err("dropped index still appears in deep query plan".to_string());
        }
        pool.with_conn(&sqlite_path, |conn| -> Result<(), String> {
            conn.execute(ADD_INDEX, []).map_err(|e| e.to_string())?;
            Ok(())
        })?;
        let restored_present = {
            let conn = open_at(&sqlite_path)?;
            index_exists(&conn, INDEX_NAME)?
        };
        if !restored_present {
            return Err("ADD INDEX did not restore entries_flag_path".to_string());
        }
        let restored_walk =
            validate_query_walk(db, &pool, &oracle, &first_query, "index restored")?;
        if restored_walk != before_walk {
            return Err("query truth changed after restoring entries_flag_path".to_string());
        }
        let (restore_integrity, restore_fk, restore_journal) = db_checks(&sqlite_path)?;
        if restore_integrity != "ok" || restore_fk != 0 || restore_journal != "wal" {
            return Err(format!(
                "database check after restoring index failed: integrity={restore_integrity}, fk={restore_fk}, journal={restore_journal}"
            ));
        }
        json!({
            "applicable": true,
            "dropped": true,
            "same_logic_after_drop": true,
            "integrity_after_drop": drop_integrity,
            "foreign_key_faults_after_drop": drop_fk,
            "restored": true,
            "same_logic_after_restore": true,
            "integrity_after_restore": restore_integrity,
            "foreign_key_faults_after_restore": restore_fk,
            "plan_was_using_index_before": first_plan_uses_index,
            "deep_plan_using_index_after_drop": dropped_plan_uses_index,
        })
    } else {
        let conn = open_at(&sqlite_path)?;
        if index_exists(&conn, INDEX_NAME)? {
            return Err("arm A unexpectedly contains entries_flag_path".to_string());
        }
        json!({"applicable": false, "index_absent": true})
    };

    // Final logical validation and truth fingerprint.
    let final_walk_sample = collect_walk_sample(db, &pool, &first_query)?;
    let (final_walk_digest, final_walk_pages) =
        validate_walk_sample(final_walk_sample, &oracle, &first_query, "final walk")?;
    let full_doc = load_wire(db, &pool, &json!({}))?;
    validate_full_doc(&full_doc, &oracle)?;
    let final_doc_digest = canonical_sha(&full_doc);
    let final_rows = oracle.entries.len();
    let final_picks = oracle.pick_keys().len();
    let (final_integrity, final_fk, final_journal) = db_checks(&sqlite_path)?;
    if final_integrity != "ok" || final_fk != 0 || final_journal != "wal" {
        return Err(format!(
            "final database check failed: integrity={final_integrity}, fk={final_fk}, journal={final_journal}"
        ));
    }
    let final_meta_version = read_meta_string(&sqlite_path, "schema_version")?;
    if final_meta_version.as_deref() != Some(SCHEMA_VERSION) {
        return Err(format!(
            "final meta schema_version mismatch: {final_meta_version:?}"
        ));
    }
    let final_index_present = {
        let conn = open_at(&sqlite_path)?;
        index_exists(&conn, INDEX_NAME)?
    };
    if final_index_present != b {
        return Err(format!(
            "final index presence mismatch: present={final_index_present}, arm B={b}"
        ));
    }

    let metrics = json!({
        "first_seen": first_seen_ms,
        "first": first_ms,
        "deep": deep_ms,
        "walk": walk_ms,
        "snapshot": snapshot_ms,
        "control": control_ms,
        "insert": insert_ms,
        "update": update_ms,
        "flip": flip_ms,
        "db_bytes": [db_len],
        "wal_bytes": [wal_len],
        "wal_flip_bytes": wal_flip_bytes,
    });
    check_metric_values(&metrics)?;

    let truth = json!({
        "rows_initial": initial_rows,
        "picks_initial": initial_picks,
        "pick_pages_initial": walk_pages.unwrap_or(0),
        "first_sha256": first_digest,
        "deep_sha256": deep_digest.unwrap_or_default(),
        "deep_cursor": deep_cursor,
        "walk_sha256": walk_digest.unwrap_or_default(),
        "snapshot_pages_initial": snapshot_pages.unwrap_or(0),
        "snapshot_sha256": snapshot_digest.unwrap_or_default(),
        "control_sha256": control_digest.unwrap_or_default(),
        "rows_final": final_rows,
        "picks_final": final_picks,
        "pick_pages_final": final_walk_pages,
        "final_walk_sha256": final_walk_digest,
        "final_doc_sha256": final_doc_digest,
        "agent_revision": oracle.agent_revision,
        "updated_at": oracle.updated_at,
    });
    let plans = json!({
        "first": first_plan,
        "deep": deep_plan,
        "control": control_plan,
    });
    let diagnostics = json!({
        "case": case,
        "arm": if b { "B" } else { "A" },
        "seed": SEED,
        "sqlite_version": rusqlite::version(),
        "fixture": {
            "rows": spec.rows,
            "pick_percent": spec.pick_percent,
            "clustered": spec.clustered,
            "write_batch": spec.write_batch,
        },
        "row_count_initial": initial_rows,
        "pick_count_initial": initial_picks,
        "row_count_final": final_rows,
        "pick_count_final": final_picks,
        "index_name": INDEX_NAME,
        "index_present_final": final_index_present,
        "schema_version": final_meta_version,
        "integrity_check": final_integrity,
        "foreign_key_faults": final_fk,
        "journal_mode": final_journal,
        "warmed": WARMED,
        "setup_checkpoints": {
            "before_index": setup_before,
            "after_index": setup_after,
            "before_writes": write_phase_checkpoint,
        },
        "old_v3_fast_path": {
            "before_index": fast_before.to_json(),
            "after_index": fast_after.to_json(),
        },
        "reopen": {
            "fresh_pool_load_ok": true,
            "fresh_pool_query_ok": true,
        },
        "rollback": {
            "injected": true,
            "mechanism": "temporary SQLite trigger aborts production meta UPDATE after entries UPSERT",
            "mid_transaction_error": true,
            "error_contains_trigger": true,
            "row_unchanged": true,
            "meta_unchanged": true,
            "integrity_ok": true,
            "trigger_removed": true,
            "retry_committed": true,
            "pool_cache_empty_after_error": rollback_cache_empty_after_error,
            "pool_cache_reopened_after_retry": rollback_cache_reopened_after_retry,
        },
        "wal_snapshot_version": {
            "reader_open_during_write": true,
            "snapshot_old_values_stable": true,
            "new_read_sees_commit": true,
            "version_page_rev_before": rev_before,
            "version_page_rev_after": rev_after,
            "version_change_between_pages": true,
            "stale_revision_write_rejected": true,
            "stale_revision_error": stale_error,
            "stale_row_unchanged": true,
            "current_revision_write_accepted": true,
            "agent_revision_final": oracle.agent_revision,
        },
        "lock": {
            "dual_connection_wal": true,
            "reader_not_blocked": true,
            "uncommitted_writer_visible_only_to_holder": true,
            "writer_error": lock_error,
            "writer_failed_before_busy_timeout": lock_failed_before_busy_timeout,
            "blocked_write_rolled_back": true,
            "retry_after_unlock_committed": true,
            "pool_cache_empty_after_error": lock_cache_empty_after_error,
            "pool_cache_reopened_after_retry": lock_cache_reopened_after_retry,
        },
        "index_revert": index_revert,
        "negative_control": negative_control,
        "plans_index_usage": {
            "first_uses_entries_flag_path": first_plan_uses_index,
            "deep_uses_entries_flag_path": deep_plan_uses_index,
            "control_uses_entries_flag_path": control_plan_uses_index,
            "planner_not_forced": true,
        },
        "wal_flip": {
            "kind": "untimed_independent_diagnostic",
            "truncate_before": {
                "mode": "TRUNCATE",
                "busy": diag_trunc_busy,
                "log_frames": diag_trunc_log,
                "checkpointed_frames": diag_trunc_cp,
                "wal_bytes_before": diag_trunc_wal_before,
                "wal_bytes_after": wal_flip_start_len,
            },
            "pool_autocheckpoint_original": original_autocheckpoint,
            "pool_autocheckpoint_during_flips": diag_pragma_during,
            "pool_autocheckpoint_restored": diag_pragma_restored,
            "pragma_disabled_during_flips": diag_pragma_disabled,
            "pragma_restored": diag_pragma_restored_ok,
            "full_checkpoint": {
                "mode": "FULL",
                "busy": diag_full_busy,
                "log_frames": diag_full_log,
                "checkpointed_frames": diag_full_cp,
            },
            "wal_bytes": wal_flip_len,
            "wal_bytes_after_full": wal_flip_len_after_full,
            "page_size": diag_page_size,
            "frames_from_wal_bytes": diag_frames_from_bytes,
            "rows_restored": diag_rows_restored,
            "meta_updated_at_restored": diag_meta_restored,
            "truth_preserved": diag_rows_restored
                && diag_meta_restored
                && diag_pragma_restored_ok
                && diag_pragma_disabled,
        },
        "wal_semantics": {
            "wal_bytes": "retained WAL file length after timed writes and FULL checkpoint; production auto-checkpoint stayed active and WAL started from TRUNCATE before writes",
            "wal_flip_bytes": "retained WAL file length from the untimed two-batch flag flip/restore diagnostic with pool connection PRAGMA wal_autocheckpoint=0 after TRUNCATE",
            "wal_flip_frames": "FULL checkpoint actual frames cross-checked against WAL file size and restored rows/meta/pragma",
        },
        "space_checkpoint": {
            "mode": "FULL",
            "busy": busy_space,
            "log_frames": log_space,
            "checkpointed_frames": checkpoint_space,
        },
    });

    Ok(json!({
        "case": case,
        "arm": if b { "B" } else { "A" },
        "metrics": metrics,
        "truth": truth,
        "plans": plans,
        "diagnostics": diagnostics,
        "index_build": index_build,
    }))
}

#[cfg(test)]
mod tests {
    include!("probe/tests.rs");
}
