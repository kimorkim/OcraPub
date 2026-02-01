use std::collections::{HashMap, HashSet};
use std::fs::{self, File};
use std::path::{Path, PathBuf};

use epub_builder::{EpubBuilder, EpubContent, ReferenceType, ZipLibrary};
use pulldown_cmark::{html, Options, Parser};

fn extract_markdown_images(markdown: &str) -> Vec<String> {
    let mut results = Vec::new();
    let mut index = 0;
    while let Some(start) = markdown[index..].find("![") {
        let start = index + start;
        if let Some(open) = markdown[start..].find("](") {
            let open = start + open + 2;
            if let Some(close) = markdown[open..].find(')') {
                let raw = markdown[open..open + close].trim().to_string();
                if !raw.is_empty() {
                    results.push(raw);
                }
                index = open + close + 1;
                continue;
            }
        }
        break;
    }
    results
}

fn extract_html_images(html: &str) -> Vec<String> {
    let mut results = Vec::new();
    let mut index = 0;
    while let Some(found) = html[index..].find("src=") {
        let pos = index + found + 4;
        let quote = html[pos..].chars().next().unwrap_or('"');
        if quote != '"' && quote != '\'' {
            index = pos + 1;
            continue;
        }
        let start = pos + 1;
        if let Some(end) = html[start..].find(quote) {
            let raw = html[start..start + end].trim().to_string();
            if !raw.is_empty() {
                results.push(raw);
            }
            index = start + end + 1;
        } else {
            break;
        }
    }
    results
}

fn normalize_src(raw: &str) -> Option<String> {
    let trimmed = raw.trim().trim_matches('<').trim_matches('>');
    if trimmed.is_empty() {
        return None;
    }
    if trimmed.starts_with("http://")
        || trimmed.starts_with("https://")
        || trimmed.starts_with("data:")
    {
        return None;
    }
    let mut parts = trimmed.split_whitespace();
    parts.next().map(|value| value.to_string())
}

fn resolve_image_path(src: &str, base_dir: Option<&Path>) -> Option<PathBuf> {
    let path = PathBuf::from(src);
    if path.is_absolute() {
        return Some(path);
    }
    base_dir.map(|base| base.join(path))
}

fn sanitize_xml(text: &str) -> String {
    text.chars()
        .filter(|ch| match *ch {
            '\t' | '\n' | '\r' => true,
            '\u{20}'..='\u{D7FF}' => true,
            '\u{E000}'..='\u{FFFD}' => true,
            '\u{10000}'..='\u{10FFFF}' => true,
            _ => false,
        })
        .collect()
}

fn guess_mime_type(path: &Path) -> &'static str {
    match path.extension().and_then(|ext| ext.to_str()).unwrap_or("").to_lowercase().as_str() {
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "svg" => "image/svg+xml",
        _ => "application/octet-stream",
    }
}

pub fn markdown_to_epub(
    markdown: &str,
    output_path: &Path,
    title: &str,
    base_dir: Option<&Path>,
    split_by_hr: bool,
) -> Result<(), String> {
    let mut options = Options::empty();
    options.insert(Options::ENABLE_TABLES);
    options.insert(Options::ENABLE_STRIKETHROUGH);
    options.insert(Options::ENABLE_FOOTNOTES);

    let sections = if split_by_hr {
        markdown
            .lines()
            .collect::<Vec<_>>()
            .split(|line| line.trim() == "---")
            .map(|chunk| chunk.join("\n"))
            .filter(|chunk| !chunk.trim().is_empty())
            .collect::<Vec<String>>()
    } else {
        vec![markdown.to_string()]
    };

    let safe_title_source = sanitize_xml(title);
    let safe_title = html_escape::encode_text(&safe_title_source);

    let mut builder = EpubBuilder::new(ZipLibrary::new().map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    builder.metadata("title", title).map_err(|e| e.to_string())?;

    let mut image_sources = extract_markdown_images(markdown);

    let mut seen = HashSet::new();
    let mut mapping = HashMap::new();
    for raw in image_sources {
        if let Some(src) = normalize_src(&raw) {
            if !seen.insert(src.clone()) {
                continue;
            }
            if let Some(path) = resolve_image_path(&src, base_dir) {
                if path.exists() {
                    let file_name = path
                        .file_name()
                        .and_then(|value| value.to_str())
                        .unwrap_or("image");
                    let mut target = format!("imgs/{file_name}");
                    let mut counter = 1;
                    while mapping.values().any(|value| value == &target) {
                        target = format!("imgs/{}_{}", counter, file_name);
                        counter += 1;
                    }
                    let bytes = fs::read(&path).map_err(|e| e.to_string())?;
                    let mime_type = guess_mime_type(&path);
                    builder
                        .add_resource(target.clone(), bytes.as_slice(), mime_type)
                        .map_err(|e| e.to_string())?;
                    mapping.insert(src, target);
                }
            }
        }
    }

    for (index, section) in sections.iter().enumerate() {
        let parser = Parser::new_ext(section, options);
        let mut body_html = String::new();
        html::push_html(&mut body_html, parser);
        let body_html = sanitize_xml(&body_html);

        let mut xhtml = format!(
            r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" lang="ko">
  <head>
    <meta charset="UTF-8" />
    <title>{title}</title>
    <style>
      body {{ font-family: "Noto Serif", serif; line-height: 1.6; padding: 1.2rem; }}
      h1, h2, h3 {{ font-weight: 600; }}
      img {{ max-width: 100%; height: auto; }}
      table {{ border-collapse: collapse; width: 100%; }}
      th, td {{ border: 1px solid #ccc; padding: 6px; }}
      code {{ font-family: "SF Mono", monospace; }}
      pre {{ background: #f3f4f6; padding: 8px; overflow: auto; }}
    </style>
  </head>
  <body>
{body}
  </body>
</html>"#,
            title = safe_title,
            body = body_html
        );

        for (original, replaced) in &mapping {
            xhtml = xhtml.replace(original, replaced);
        }

        let content_name = if split_by_hr {
            format!("section-{:04}.xhtml", index + 1)
        } else {
            "content.xhtml".to_string()
        };
        let content_title = if split_by_hr {
            format!("{title} {idx}", title = title, idx = index + 1)
        } else {
            title.to_string()
        };

        builder
            .add_content(
                EpubContent::new(content_name, xhtml.as_bytes())
                    .title(content_title)
                    .reftype(ReferenceType::Text),
            )
            .map_err(|e| e.to_string())?;
    }

    let mut output = File::create(output_path).map_err(|e| e.to_string())?;
    builder.generate(&mut output).map_err(|e| e.to_string())?;
    Ok(())
}
