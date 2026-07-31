mod epub;

use chrono::Local;
use lopdf::Document;
use serde::{Deserialize, Serialize};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};
use tauri::{Emitter, Manager};
use tauri_plugin_opener::OpenerExt;

static CONVERSION_BUSY: AtomicBool = AtomicBool::new(false);

struct ConversionGuard;

impl ConversionGuard {
    fn acquire() -> Result<Self, String> {
        CONVERSION_BUSY
            .compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
            .map(|_| Self)
            .map_err(|_| "Another conversion is already running.".to_string())
    }
}

impl Drop for ConversionGuard {
    fn drop(&mut self) {
        CONVERSION_BUSY.store(false, Ordering::Release);
    }
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
struct RuntimeInfo {
    runtime: String,
    device: String,
    experimental: bool,
    warning: Option<String>,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
struct RuntimeOptions {
    llama_server_path: Option<String>,
    llama_model_path: Option<String>,
    llama_mmproj_path: Option<String>,
}

#[derive(Deserialize)]
struct ScriptResult {
    markdown_path: String,
    markdown: String,
    warning: Option<String>,
    runtime: RuntimeInfo,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ConvertResult {
    markdown_path: String,
    markdown: String,
    output_dir: String,
    epub_path: Option<String>,
    warning: Option<String>,
    runtime: RuntimeInfo,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ProgressPayload<'a> {
    job_id: &'a str,
    stage: &'a str,
    message: &'a str,
    progress: u8,
    elapsed_seconds: u64,
    eta_seconds: Option<u64>,
}

fn resolve_python() -> Result<String, String> {
    if let Ok(python) = env::var("OCR_PYTHON") {
        return Ok(python);
    }
    if Command::new("python3").arg("--version").output().is_ok() {
        return Ok("python3".to_string());
    }
    if Command::new("python").arg("--version").output().is_ok() {
        return Ok("python".to_string());
    }
    Err("Python 실행 경로를 찾을 수 없습니다. OCR_PYTHON 환경 변수를 설정하세요.".into())
}

fn resolve_script_path(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    if let Ok(path) = env::var("OCR_SCRIPT_PATH") {
        return Ok(PathBuf::from(path));
    }
    let dev_path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("python/ocr_pipeline.py");
    if dev_path.exists() {
        return Ok(dev_path);
    }
    let resource_dir = app.path().resource_dir().map_err(|e| e.to_string())?;
    let resource_path = resource_dir.join("python/ocr_pipeline.py");
    if resource_path.exists() {
        return Ok(resource_path);
    }
    Err("OCR 스크립트 경로를 찾을 수 없습니다. OCR_SCRIPT_PATH를 설정하세요.".into())
}

fn read_markdown_from_path(path: &Path) -> Result<String, String> {
    fs::read_to_string(path).map_err(|e| e.to_string())
}

fn rewrite_image_dir(markdown: &str, image_dir_name: &str) -> String {
    if image_dir_name == "imgs" {
        return markdown.to_string();
    }
    let target = format!("{}/", image_dir_name);
    let mut updated = markdown.to_string();
    updated = updated.replace("](imgs/", &format!("]({target}"));
    updated = updated.replace("(imgs/", &format!("({target}"));
    updated = updated.replace("src=\"imgs/", &format!("src=\"{target}"));
    updated = updated.replace("src='imgs/", &format!("src='{target}"));
    updated = updated.replace("src=\\\"imgs/", &format!("src=\\\"{target}"));
    updated
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ConvertRequest {
    job_id: String,
    pdf_path: String,
    output_dir: String,
    output_stem: String,
    device: Option<String>,
    runtime_options: RuntimeOptions,
    epub: Option<EpubRequest>,
}

#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
struct EpubRequest {
    output_path: String,
    title: Option<String>,
    split_by_hr: Option<bool>,
}

fn emit_progress(
    app: &tauri::AppHandle,
    job_id: &str,
    stage: &str,
    message: &str,
    progress: u8,
    elapsed_seconds: u64,
    eta_seconds: Option<u64>,
) {
    let _ = app.emit(
        "ocr:progress",
        ProgressPayload {
            job_id,
            stage,
            message,
            progress,
            elapsed_seconds,
            eta_seconds,
        },
    );
}

fn available_path(dir: &Path, stem: &str, extension: &str) -> PathBuf {
    for suffix in 1.. {
        let name = if suffix == 1 {
            stem.to_string()
        } else {
            format!("{stem}-{suffix}")
        };
        let candidate = if extension.is_empty() {
            dir.join(name)
        } else {
            dir.join(format!("{name}.{extension}"))
        };
        if !candidate.exists() {
            return candidate;
        }
    }
    unreachable!()
}

fn promote_artifacts(artifacts: &[(PathBuf, PathBuf)]) -> Result<(), String> {
    for (_, destination) in artifacts {
        if destination.exists() {
            return Err(format!(
                "Final output already exists: {}",
                destination.display()
            ));
        }
    }

    let mut promoted: Vec<(PathBuf, PathBuf)> = Vec::new();
    for (source, destination) in artifacts {
        if let Err(error) = fs::rename(source, destination) {
            let mut rollback_errors = Vec::new();
            for (staged, final_path) in promoted.iter().rev() {
                if let Err(rollback_error) = fs::rename(final_path, staged) {
                    let remove_result = if final_path.is_dir() {
                        fs::remove_dir_all(final_path)
                    } else {
                        fs::remove_file(final_path)
                    };
                    if let Err(remove_error) = remove_result {
                        rollback_errors.push(format!(
                            "{}: {rollback_error}; cleanup: {remove_error}",
                            final_path.display()
                        ));
                    }
                }
            }
            let rollback_note = if rollback_errors.is_empty() {
                String::new()
            } else {
                format!(" Rollback failed: {}", rollback_errors.join("; "))
            };
            return Err(format!(
                "Could not promote {}: {error}.{rollback_note}",
                destination.display()
            ));
        }
        promoted.push((source.clone(), destination.clone()));
    }
    Ok(())
}

fn parse_script_result(output: &std::process::Output) -> Result<ScriptResult, String> {
    let stdout = String::from_utf8_lossy(&output.stdout);
    let stderr = String::from_utf8_lossy(&output.stderr);
    let last_line = stdout
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .last()
        .ok_or_else(|| format!("OCR 출력이 비어 있습니다. stderr: {stderr}"))?;
    serde_json::from_str(last_line)
        .map_err(|e| format!("OCR 출력 파싱 실패: {e}. stdout: {stdout} stderr: {stderr}"))
}

fn read_child_stderr(path: &Path) -> String {
    match fs::read(path) {
        Ok(bytes) => String::from_utf8_lossy(&bytes).into_owned(),
        Err(error) => format!("Unable to read OCR stderr: {error}"),
    }
}

#[tauri::command]
async fn detect_ocr_runtime(
    app: tauri::AppHandle,
    device: String,
    runtime_options: RuntimeOptions,
) -> Result<RuntimeInfo, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let output = Command::new(resolve_python()?)
            .arg(resolve_script_path(&app)?)
            .arg("--probe")
            .env("OCRA_DEVICE", device)
            .env(
                "OCRA_RUNTIME_OPTIONS",
                serde_json::to_string(&runtime_options).map_err(|e| e.to_string())?,
            )
            .output()
            .map_err(|e| e.to_string())?;
        let stdout = String::from_utf8_lossy(&output.stdout);
        let stderr = String::from_utf8_lossy(&output.stderr);
        if !output.status.success() {
            return Err(format!("OCR runtime probe failed: {stderr}"));
        }
        let last_line = stdout
            .lines()
            .map(str::trim)
            .filter(|line| !line.is_empty())
            .last()
            .ok_or_else(|| format!("OCR runtime probe returned no JSON. stderr: {stderr}"))?;
        serde_json::from_str(last_line)
            .map_err(|e| format!("OCR runtime probe JSON parse failed: {e}. stdout: {stdout}"))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn get_pdf_page_count(path: &Path) -> Result<usize, String> {
    let document = Document::load(path).map_err(|e| e.to_string())?;
    Ok(document.get_pages().len())
}

#[derive(Deserialize)]
struct ProgressFile {
    stage: Option<String>,
    page: Option<u32>,
    total: Option<u32>,
    message: Option<String>,
    progress: Option<u8>,
}

fn read_progress_file(path: &Path) -> Option<ProgressFile> {
    let text = fs::read_to_string(path).ok()?;
    serde_json::from_str::<ProgressFile>(&text).ok()
}

#[tauri::command]
async fn convert_pdf_to_markdown(
    app: tauri::AppHandle,
    request: ConvertRequest,
) -> Result<ConvertResult, String> {
    let _conversion_guard = ConversionGuard::acquire()?;
    let app_handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let start = Instant::now();
        let effective_device = request.device.clone().unwrap_or_else(|| "auto".to_string());
        let final_dir = PathBuf::from(&request.output_dir);
        fs::create_dir_all(&final_dir).map_err(|e| e.to_string())?;
        if let Some(epub_request) = &request.epub {
            let epub_parent = Path::new(&epub_request.output_path)
                .parent()
                .ok_or_else(|| "EPUB output path is invalid.".to_string())?;
            let canonical_final_dir = fs::canonicalize(&final_dir).map_err(|e| e.to_string())?;
            let canonical_epub_parent =
                fs::canonicalize(epub_parent).map_err(|_| {
                    "Atomic PDF conversion requires EPUB output in the same outputDir as Markdown and images."
                        .to_string()
                })?;
            if canonical_epub_parent != canonical_final_dir {
                return Err(
                    "Atomic PDF conversion requires EPUB output in the same outputDir as Markdown and images."
                        .to_string(),
                );
            }
        }
        let timestamp = Local::now().format("%Y%m%d-%H%M%S-%f").to_string();
        let run_dir = final_dir.join(format!(".ocra-run-{timestamp}-{}", std::process::id()));
        fs::create_dir(&run_dir).map_err(|e| e.to_string())?;

        let conversion = (|| -> Result<ConvertResult, String> {
            emit_progress(
                &app_handle,
                &request.job_id,
                "prepare",
                "출력 위치 준비",
                10,
                0,
                None,
            );
            emit_progress(
                &app_handle,
                &request.job_id,
                "bootstrap",
                "Python 준비",
                25,
                start.elapsed().as_secs(),
                None,
            );
            let python = resolve_python()?;
            let script_path = resolve_script_path(&app_handle)?;
            let total_pages = get_pdf_page_count(Path::new(&request.pdf_path)).unwrap_or(0);
            let progress_file = run_dir.join("progress.json");
            let result_json_path = run_dir.join("result.json");
            let stderr_path = run_dir.join("stderr.log");

            let file_bytes = fs::metadata(&request.pdf_path)
                .map(|meta| meta.len())
                .unwrap_or(0);
            let size_mb = (file_bytes as f64 / (1024.0 * 1024.0)).max(0.1);
            let expected_seconds = (size_mb * 4.0 + 8.0).clamp(20.0, 900.0);
            emit_progress(
                &app_handle,
                &request.job_id,
                "ocr",
                "OCR 실행 중",
                35,
                start.elapsed().as_secs(),
                Some(expected_seconds as u64),
            );

            let mut cmd = Command::new(python);
            cmd.arg(script_path)
                .arg("--input")
                .arg(&request.pdf_path)
                .arg("--output")
                .arg(&run_dir)
                .arg("--progress-file")
                .arg(&progress_file)
                .arg("--total-pages")
                .arg(total_pages.to_string())
                .arg("--result-json")
                .arg(&result_json_path)
                .env("PYTHONUNBUFFERED", "1")
                .env("OCRA_DEVICE", effective_device)
                .env(
                    "OCRA_RUNTIME_OPTIONS",
                    serde_json::to_string(&request.runtime_options).map_err(|e| e.to_string())?,
                )
                .stderr(Stdio::from(
                    fs::File::create(&stderr_path).map_err(|e| e.to_string())?,
                ));

            let mut child = cmd.spawn().map_err(|e| e.to_string())?;
            loop {
                if child.try_wait().map_err(|e| e.to_string())?.is_some() {
                    break;
                }
                if let Some(progress) = read_progress_file(&progress_file) {
                    if let (Some(page), Some(total)) = (progress.page, progress.total) {
                        let pct = if total > 0 {
                            (page as f64 / total as f64 * 100.0).min(99.0)
                        } else {
                            0.0
                        };
                        let eta = if page > 0 && total > 0 {
                            let elapsed = start.elapsed().as_secs_f64();
                            let remaining = total.saturating_sub(page) as f64;
                            Some((elapsed / page as f64 * remaining).round() as u64)
                        } else {
                            None
                        };
                        let message = progress
                            .message
                            .unwrap_or_else(|| format!("페이지 {page}/{total}"));
                        emit_progress(
                            &app_handle,
                            &request.job_id,
                            "ocr",
                            &message,
                            pct.round() as u8,
                            start.elapsed().as_secs(),
                            eta,
                        );
                    } else {
                        let stage = progress.stage.unwrap_or_else(|| "ocr".to_string());
                        let message = progress.message.unwrap_or_else(|| "OCR 실행 중".to_string());
                        emit_progress(
                            &app_handle,
                            &request.job_id,
                            &stage,
                            &message,
                            progress.progress.unwrap_or(0),
                            start.elapsed().as_secs(),
                            None,
                        );
                    }
                } else {
                    let elapsed = start.elapsed().as_secs_f64();
                    let pct = (elapsed / expected_seconds * 90.0 + 5.0).clamp(5.0, 90.0);
                    emit_progress(
                        &app_handle,
                        &request.job_id,
                        "ocr",
                        "OCR 실행 중",
                        pct.round() as u8,
                        start.elapsed().as_secs(),
                        Some((expected_seconds - elapsed).max(0.0) as u64),
                    );
                }
                std::thread::sleep(Duration::from_millis(500));
            }

            let output = child.wait_with_output().map_err(|e| e.to_string())?;
            if !output.status.success() {
                return Err(format!(
                    "OCR 실행 실패: {}",
                    read_child_stderr(&stderr_path)
                ));
            }

            emit_progress(
                &app_handle,
                &request.job_id,
                "post",
                "결과 처리 중",
                90,
                start.elapsed().as_secs(),
                Some(3),
            );
            let script_result = if result_json_path.exists() {
                let json_text = fs::read_to_string(&result_json_path).map_err(|e| e.to_string())?;
                serde_json::from_str::<ScriptResult>(&json_text)
                    .map_err(|e| format!("OCR 결과 JSON 파싱 실패: {e}"))?
            } else {
                parse_script_result(&output)?
            };

            let source_markdown =
                fs::canonicalize(&script_result.markdown_path).map_err(|e| e.to_string())?;
            let canonical_run_dir = fs::canonicalize(&run_dir).map_err(|e| e.to_string())?;
            if !source_markdown.starts_with(&canonical_run_dir) {
                return Err("OCR output escaped its temporary run directory.".to_string());
            }

            let target_markdown = available_path(&final_dir, &request.output_stem, "md");
            let target_stem = target_markdown
                .file_stem()
                .and_then(|value| value.to_str())
                .ok_or_else(|| "저장 파일 이름이 올바르지 않습니다.".to_string())?;
            let source_images = run_dir.join("imgs");
            let target_images = available_path(&final_dir, &format!("{target_stem}-imgs"), "");
            let image_dir_name = target_images
                .file_name()
                .and_then(|value| value.to_str())
                .ok_or_else(|| "이미지 폴더 이름이 올바르지 않습니다.".to_string())?;
            let markdown_text = if source_images.exists() {
                rewrite_image_dir(&script_result.markdown, image_dir_name)
            } else {
                script_result.markdown.clone()
            };

            let (staged_epub, target_epub) = if let Some(epub_request) = &request.epub {
                let requested_path = PathBuf::from(&epub_request.output_path);
                let epub_stem = requested_path
                    .file_stem()
                    .and_then(|value| value.to_str())
                    .filter(|value| !value.is_empty())
                    .ok_or_else(|| "EPUB output name is invalid.".to_string())?;
                let target = available_path(&final_dir, epub_stem, "epub");
                let staged = run_dir.join("result.epub");
                epub::markdown_to_epub(
                    &script_result.markdown,
                    &staged,
                    epub_request.title.as_deref().unwrap_or(target_stem),
                    Some(&run_dir),
                    epub_request.split_by_hr.unwrap_or(false),
                )?;
                (Some(staged), Some(target))
            } else {
                (None, None)
            };

            fs::write(&source_markdown, &markdown_text).map_err(|e| e.to_string())?;

            let _ = fs::remove_file(&result_json_path);
            let _ = fs::remove_file(&progress_file);
            let mut artifacts = vec![(source_markdown.clone(), target_markdown.clone())];
            if source_images.exists() {
                artifacts.push((source_images, target_images));
            }
            if let (Some(staged), Some(target)) = (&staged_epub, &target_epub) {
                artifacts.push((staged.clone(), target.clone()));
            }
            promote_artifacts(&artifacts)?;

            emit_progress(
                &app_handle,
                &request.job_id,
                "done",
                "완료",
                100,
                start.elapsed().as_secs(),
                Some(0),
            );
            Ok(ConvertResult {
                markdown_path: target_markdown.to_string_lossy().to_string(),
                markdown: markdown_text,
                output_dir: final_dir.to_string_lossy().to_string(),
                epub_path: target_epub.map(|path| path.to_string_lossy().to_string()),
                warning: script_result.warning,
                runtime: script_result.runtime,
            })
        })();

        let cleanup = fs::remove_dir_all(&run_dir).map_err(|e| e.to_string());
        match (conversion, cleanup) {
            (Err(error), Err(cleanup_error)) => Err(format!(
                "{error} Temporary output cleanup failed: {cleanup_error}"
            )),
            (Err(error), _) => Err(error),
            (Ok(mut result), Err(cleanup_error)) => {
                let cleanup_warning =
                    format!("Temporary output cleanup failed: {cleanup_error}");
                result.warning = Some(match result.warning {
                    Some(warning) => format!("{warning} {cleanup_warning}"),
                    None => cleanup_warning,
                });
                Ok(result)
            }
            (Ok(result), Ok(())) => Ok(result),
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ExportRequest {
    markdown_path: Option<String>,
    markdown: Option<String>,
    output_epub_path: String,
    title: Option<String>,
    split_by_hr: Option<bool>,
}

#[tauri::command]
fn export_markdown_to_epub(request: ExportRequest) -> Result<String, String> {
    let markdown_path = request.markdown_path.clone();
    let markdown = match request.markdown {
        Some(value) if !value.trim().is_empty() => value,
        _ => {
            let path = markdown_path
                .clone()
                .ok_or_else(|| "Markdown 경로가 없습니다.".to_string())?;
            read_markdown_from_path(Path::new(&path))?
        }
    };
    let title = request.title.unwrap_or_else(|| "Export".to_string());
    let base_dir = markdown_path
        .as_ref()
        .and_then(|path| Path::new(path).parent())
        .map(|path| path.to_path_buf());
    let requested_path = PathBuf::from(&request.output_epub_path);
    let target_dir = requested_path
        .parent()
        .ok_or_else(|| "EPUB output path is invalid.".to_string())?;
    fs::create_dir_all(target_dir).map_err(|e| e.to_string())?;
    let target_stem = requested_path
        .file_stem()
        .and_then(|value| value.to_str())
        .filter(|value| !value.is_empty())
        .ok_or_else(|| "EPUB output name is invalid.".to_string())?;
    let target_path = available_path(target_dir, target_stem, "epub");
    let timestamp = Local::now().format("%Y%m%d-%H%M%S-%f").to_string();
    let run_dir = target_dir.join(format!(".ocra-epub-{timestamp}-{}", std::process::id()));
    fs::create_dir(&run_dir).map_err(|e| e.to_string())?;
    let staged_path = run_dir.join("result.epub");

    let export = epub::markdown_to_epub(
        &markdown,
        &staged_path,
        &title,
        base_dir.as_deref(),
        request.split_by_hr.unwrap_or(false),
    )
    .and_then(|_| promote_artifacts(&[(staged_path, target_path.clone())]))
    .map(|_| target_path.to_string_lossy().to_string());
    let cleanup = fs::remove_dir_all(&run_dir).map_err(|e| e.to_string());
    match (export, cleanup) {
        (Err(error), Err(cleanup_error)) => Err(format!(
            "{error} Temporary output cleanup failed: {cleanup_error}"
        )),
        (Err(error), _) => Err(error),
        (Ok(path), _) => Ok(path),
    }
}

#[tauri::command]
fn load_markdown(path: String) -> Result<String, String> {
    read_markdown_from_path(Path::new(&path))
}

fn canonical_document_path(path: &Path) -> Result<PathBuf, String> {
    let path = fs::canonicalize(path).map_err(|e| format!("Document path is invalid: {e}"))?;
    if !path.is_file() {
        return Err("Document path must be an existing regular file.".to_string());
    }
    let extension = path
        .extension()
        .and_then(|value| value.to_str())
        .map(str::to_ascii_lowercase);
    if !matches!(extension.as_deref(), Some("pdf" | "md" | "epub")) {
        return Err("Only PDF, Markdown, and EPUB documents can be opened.".to_string());
    }
    Ok(path)
}

#[tauri::command]
fn open_local_document(app: tauri::AppHandle, path: String) -> Result<(), String> {
    let path = canonical_document_path(Path::new(&path))?
        .to_str()
        .ok_or_else(|| "Document path is not valid Unicode.".to_string())?
        .to_owned();
    app.opener()
        .open_path(path, None::<&str>)
        .map_err(|e| e.to_string())
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![
            detect_ocr_runtime,
            convert_pdf_to_markdown,
            export_markdown_to_epub,
            load_markdown,
            open_local_document
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_runtime_info() {
        let info: RuntimeInfo = serde_json::from_str(
            r#"{"runtime":"vulkan","device":"AMD Radeon","experimental":true,"warning":null}"#,
        )
        .unwrap();
        assert_eq!(info.runtime, "vulkan");
        assert!(info.experimental);
    }

    #[test]
    fn finds_next_available_output_path() {
        let test_dir = std::env::temp_dir().join(format!(
            "ocra-available-path-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&test_dir).unwrap();
        fs::write(test_dir.join("report.md"), "").unwrap();
        fs::write(test_dir.join("report-2.md"), "").unwrap();

        assert_eq!(
            available_path(&test_dir, "report", "md"),
            test_dir.join("report-3.md")
        );

        fs::remove_dir_all(&test_dir).unwrap();
    }

    #[test]
    fn rejects_overlapping_conversions_and_releases_after_drop() {
        let first = ConversionGuard::acquire().unwrap();
        assert_eq!(
            ConversionGuard::acquire().err().as_deref(),
            Some("Another conversion is already running.")
        );
        drop(first);
        assert!(ConversionGuard::acquire().is_ok());
    }

    #[test]
    fn rolls_back_already_promoted_artifacts_when_a_later_move_fails() {
        let test_dir = std::env::temp_dir().join(format!(
            "ocra-promotion-rollback-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&test_dir).unwrap();
        let staged_markdown = test_dir.join("staged.md");
        let missing_epub = test_dir.join("missing.epub");
        let final_markdown = test_dir.join("final.md");
        let final_epub = test_dir.join("final.epub");
        fs::write(&staged_markdown, "keep").unwrap();

        assert!(promote_artifacts(&[
            (staged_markdown.clone(), final_markdown.clone()),
            (missing_epub, final_epub),
        ])
        .is_err());
        assert_eq!(fs::read_to_string(&staged_markdown).unwrap(), "keep");
        assert!(!final_markdown.exists());

        fs::remove_dir_all(&test_dir).unwrap();
    }

    #[test]
    fn parses_model_progress_and_emits_a_job_scoped_zero_percent_event() {
        let progress: ProgressFile =
            serde_json::from_str(r#"{"stage":"model","message":"Preparing model","progress":0}"#)
                .unwrap();
        assert_eq!(progress.stage.as_deref(), Some("model"));
        assert_eq!(progress.progress, Some(0));
        assert_eq!(progress.page, None);
        let event = serde_json::to_value(ProgressPayload {
            job_id: "job-1",
            stage: "model",
            message: "Preparing model",
            progress: 0,
            elapsed_seconds: 3,
            eta_seconds: None,
        })
        .unwrap();
        assert_eq!(event["jobId"], "job-1");
        assert_eq!(event["stage"], "model");
        assert_eq!(event["progress"], 0);
    }

    #[test]
    fn reads_file_backed_child_stderr() {
        let test_dir = std::env::temp_dir().join(format!(
            "ocra-stderr-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&test_dir).unwrap();
        let stderr_path = test_dir.join("stderr.log");
        fs::write(&stderr_path, "pipeline failed").unwrap();

        assert_eq!(read_child_stderr(&stderr_path), "pipeline failed");
        fs::write(&stderr_path, b"pipeline failed: \xff").unwrap();
        assert_eq!(read_child_stderr(&stderr_path), "pipeline failed: �");

        fs::remove_dir_all(&test_dir).unwrap();
    }

    #[test]
    fn canonicalizes_supported_local_documents() {
        let test_dir = std::env::temp_dir().join(format!(
            "ocra-open-document-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&test_dir).unwrap();

        for extension in ["pdf", "MD", "epub"] {
            let path = test_dir.join(format!("document.{extension}"));
            fs::write(&path, "").unwrap();
            assert_eq!(
                canonical_document_path(&path).unwrap(),
                fs::canonicalize(path).unwrap()
            );
        }

        fs::remove_dir_all(&test_dir).unwrap();
    }

    #[test]
    fn rejects_non_document_paths() {
        let test_dir = std::env::temp_dir().join(format!(
            "ocra-reject-document-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&test_dir).unwrap();
        let unsupported = test_dir.join("document.txt");
        fs::write(&unsupported, "").unwrap();

        assert!(canonical_document_path(&test_dir.join("missing.pdf")).is_err());
        assert!(canonical_document_path(&test_dir).is_err());
        assert!(canonical_document_path(&unsupported).is_err());

        fs::remove_dir_all(&test_dir).unwrap();
    }
}
