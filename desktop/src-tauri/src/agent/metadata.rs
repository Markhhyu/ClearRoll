use super::{CONTRACT, Failure};
use crate::{agent_files, packs};
use serde_json::{Value, json};
use std::{env, fs, path::Path};

const BUILTIN_STOCKS: &str =
    include_str!("../../../../assets/FilmStocks/StockCatalog.json");

fn string_or<'a>(value: &'a Value, fallback: &'a str) -> &'a str {
    value.as_str().unwrap_or(fallback)
}

pub(super) fn stock_catalog(root: &Path) -> Result<Vec<Value>, Failure> {
    let path = env::var_os("CLEARROLL_AGENT_CATALOG")
        .filter(|p| !p.is_empty())
        .or_else(|| env::var_os("SPEKTRALAB_AGENT_CATALOG").filter(|p| !p.is_empty()));
    let raw = match path {
        Some(path) => fs::read_to_string(path).map_err(|e| Failure::failed(e.to_string()))?,
        None => BUILTIN_STOCKS.to_owned(),
    };
    let catalog: Value = serde_json::from_str(&raw).map_err(|e| Failure::failed(e.to_string()))?;
    let mut stocks = catalog["stocks"]
        .as_array()
        .cloned()
        .ok_or_else(|| Failure::failed("Stock catalog must contain a stocks array"))?;
    let active = packs::active_profile_stocks(&root.join("Packs")).map_err(Failure::refused)?;
    for stock in active {
        let id = stock["id"].as_str().unwrap_or_default();
        if stocks.iter().any(|s| s["id"] == id) {
            continue;
        }
        stocks.push(json!({
            "id": id,
            "name": string_or(&stock["name"], id),
            "stage": string_or(&stock["stage"], "filming"),
            "use": string_or(&stock["use"], "still"),
            "type": stock["type"],
            "targetPrint": stock["targetPrint"],
            "monochrome": stock["monochrome"] == true,
            "hasPreviewLUT": false,
            "pack": {"id": stock["pack"]["id"], "version": stock["pack"]["version"]},
        }));
    }
    Ok(stocks)
}

pub(super) fn call(root: &Path, name: &str) -> Result<Value, Failure> {
    if name == "list_recipes" {
        return Ok(json!({"recipes": decode_recipes(&agent_files::saved_recipes(root))}));
    }
    let stocks = stock_catalog(root)?;
    let films: Vec<_> = stocks.iter().filter(|s| s["stage"] == "filming").collect();
    let papers: Vec<_> = stocks.iter().filter(|s| s["stage"] == "printing").collect();
    if name == "list_stocks" {
        return Ok(json!({"films": films, "papers": papers}));
    }
    let mut fields = CONTRACT["fields"].clone();
    for field in fields.as_array_mut().unwrap() {
        let source = match field["path"].as_str() {
            Some("params.filmStock") => &films,
            Some("params.printStock") => &papers,
            _ => continue,
        };
        field["enum"] = json!(source.iter().map(|s| &s["id"]).collect::<Vec<_>>());
    }
    Ok(json!({
        "version": 2,
        "sections": ["params", "adjustments", "geometry", "decode", "noFilm", "border"],
        "fields": fields,
        "creativeTools": *super::creative::TOOLS,
    }))
}

pub(super) fn decode_recipes(saved: &Value) -> Vec<Value> {
    let defaults = CONTRACT["defaultRecipes"].as_array().unwrap();
    let tokens = CONTRACT["nameTokens"].as_array().unwrap();
    let Some(saved) = saved.as_array() else {
        return defaults.clone();
    };
    let valid_tokens = |value: &Value| -> Vec<Value> {
        value
            .as_array()
            .into_iter()
            .flatten()
            .filter(|t| tokens.contains(t))
            .cloned()
            .collect()
    };
    let mut recipes = Vec::new();
    let mut recovered = Vec::new();
    for entry in saved.iter().filter(|r| r.is_object() || r.is_array()) {
        let base = defaults
            .iter()
            .find(|d| d["format"] == entry["format"])
            .unwrap_or(&defaults[0]);
        let mut recipe = base.clone();
        if let Some(object) = entry.as_object() {
            recipe.as_object_mut().unwrap().extend(object.clone());
        }
        let i = recipes.len();
        if !entry["id"].is_string() {
            recipe["id"] = json!(format!("r{i}"));
        }
        if let Some(compression) = entry.get("tiffCompression") {
            recipe["tiffCompression"] = match compression.as_str() {
                Some("deflate" | "lzw") => compression.clone(),
                _ => json!("none"),
            };
        }
        for flag in ["embedsPreview", "instantFrame"] {
            if let Some(value) = entry.get(flag) {
                recipe[flag] = json!(value == true);
            }
        }
        let naming = &entry["naming"];
        let mut order = valid_tokens(&naming["order"]);
        let remaining: Vec<_> = tokens
            .iter()
            .filter(|t| !order.contains(t))
            .cloned()
            .collect();
        order.extend(remaining);
        let mut chosen = valid_tokens(&naming["tokens"]);
        if chosen.is_empty() {
            chosen.push(json!("originalName"));
        }
        recipe["naming"] = json!({"order": order, "tokens": chosen, "separator": string_or(&naming["separator"], "_")});
        if let Some(builtin) = defaults
            .iter()
            .find(|d| d["id"] == recipe["id"] && *d != &recipe)
        {
            let mut custom = std::mem::replace(&mut recipe, builtin.clone());
            custom["id"] = json!(format!("custom-recovered-{i}"));
            custom["name"] = json!(format!(
                "{} (custom)",
                super::protocol::display_value(&custom["name"])
            ));
            recovered.push(custom);
        }
        recipes.push(recipe);
    }
    if recipes.is_empty() {
        return defaults.clone();
    }
    recipes.extend(recovered);
    recipes
}
