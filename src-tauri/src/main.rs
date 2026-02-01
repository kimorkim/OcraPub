mod epub;

use chrono::Local;
use lopdf::Document;
use serde::{Deserialize, Serialize};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};
use tauri::{Emitter, Manager};

#[derive(Deserialize)]
struct ScriptResult {
    markdown_path: String,
    markdown: String,
    warning: Option<String>,
}

#[derive(Serialize)]
struct ConvertResult {
    markdown_path: String,
    markdown: String,
    output_dir: String,
    warning: Option<String>,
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
    pdf_path: String,
    output_dir: Option<String>,
    output_markdown_path: Option<String>,
    device: Option<String>,
    model: Option<String>,
    lighton_force_cpu: Option<bool>,
    lighton_extract_images: Option<bool>,
}

fn emit_progress(
    app: &tauri::AppHandle,
    stage: &str,
    message: &str,
    progress: u8,
    elapsed_seconds: u64,
    eta_seconds: Option<u64>,
) {
    let _ = app.emit(
        "ocr:progress",
        serde_json::json!({
            "stage": stage,
            "message": message,
            "progress": progress,
            "elapsedSeconds": elapsed_seconds,
            "etaSeconds": eta_seconds
        }),
    );
}

fn copy_dir_recursive(source: &Path, target: &Path) -> Result<(), String> {
    fs::create_dir_all(target).map_err(|e| e.to_string())?;
    for entry in fs::read_dir(source).map_err(|e| e.to_string())? {
        let entry = entry.map_err(|e| e.to_string())?;
        let path = entry.path();
        let file_name = path
            .file_name()
            .and_then(|value| value.to_str())
            .ok_or_else(|| "파일 이름을 읽을 수 없습니다.".to_string())?;
        let dest_path = target.join(file_name);
        if path.is_dir() {
            copy_dir_recursive(&path, &dest_path)?;
        } else if path.is_file() {
            if file_name == "result.json" || file_name == "progress.json" {
                continue;
            }
            fs::copy(&path, &dest_path).map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

fn copy_output_files(
    source_dir: &Path,
    target_dir: &Path,
    source_markdown: &Path,
    target_markdown: &Path,
) -> Result<(), String> {
    fs::create_dir_all(target_dir).map_err(|e| e.to_string())?;
    // Copy entire output tree so imgs/ is preserved.
    copy_dir_recursive(source_dir, target_dir)?;
    // Ensure markdown file name matches user target.
    fs::copy(source_markdown, target_markdown).map_err(|e| e.to_string())?;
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

fn get_pdf_page_count(path: &Path) -> Result<usize, String> {
    let document = Document::load(path).map_err(|e| e.to_string())?;
    Ok(document.get_pages().len())
}

#[derive(Deserialize)]
struct ProgressFile {
    page: u32,
    total: u32,
    message: Option<String>,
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
    let app_handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let start = Instant::now();
        let mut warning: Option<String> = None;
        let mut effective_device = request
            .device
            .clone()
            .unwrap_or_else(|| "auto".to_string());
        if effective_device == "gpu" && cfg!(target_os = "macos") {
            warning = Some(
                "GPU 가속은 macOS에서 CUDA 미지원으로 사용할 수 없어 CPU로 전환합니다."
                    .to_string(),
            );
            effective_device = "cpu".to_string();
        }

        emit_progress(&app_handle, "prepare", "출력 위치 준비", 10, 0, None);
        let base_dir = match request.output_dir {
            Some(path) => PathBuf::from(path),
            None => app_handle
                .path()
                .app_data_dir()
                .map_err(|e| e.to_string())?,
        };
        let output_base = base_dir.join("ocr_outputs");
        fs::create_dir_all(&output_base).map_err(|e| e.to_string())?;

        let timestamp = Local::now().format("%Y%m%d-%H%M%S").to_string();
        let output_dir = output_base.join(format!("run-{timestamp}"));
        fs::create_dir_all(&output_dir).map_err(|e| e.to_string())?;

        emit_progress(
            &app_handle,
            "bootstrap",
            "Python 준비",
            25,
            start.elapsed().as_secs(),
            None,
        );
        let python = resolve_python()?;
        let script_path = resolve_script_path(&app_handle)?;

        let total_pages = get_pdf_page_count(Path::new(&request.pdf_path)).unwrap_or(0);
        let progress_file = output_dir.join("progress.json");

        let file_bytes = fs::metadata(&request.pdf_path)
            .map(|meta| meta.len())
            .unwrap_or(0);
        let size_mb = (file_bytes as f64 / (1024.0 * 1024.0)).max(0.1);
        let expected_seconds = (size_mb * 4.0 + 8.0).clamp(20.0, 900.0);

        emit_progress(
            &app_handle,
            "ocr",
            "OCR 실행 중",
            35,
            start.elapsed().as_secs(),
            Some(expected_seconds as u64),
        );

        let result_json_path = output_dir.join("result.json");
        let mut cmd = Command::new(python);
        cmd.arg(script_path)
            .arg("--input")
            .arg(&request.pdf_path)
            .arg("--output")
            .arg(&output_dir)
            .arg("--progress-file")
            .arg(&progress_file)
            .arg("--total-pages")
            .arg(total_pages.to_string())
            .arg("--result-json")
            .arg(&result_json_path)
            .env("PYTHONUNBUFFERED", "1");
        cmd.env("OCRA_DEVICE", effective_device);
        if let Some(model) = request.model.as_ref() {
            cmd.env("OCRA_MODEL", model);
        }
        if request.lighton_force_cpu.unwrap_or(false) {
            cmd.env("OCRA_LIGHTON_FORCE_CPU", "1");
        }
        if request.lighton_extract_images.unwrap_or(false) {
            cmd.env("OCRA_LIGHTON_EXTRACT_IMAGES", "1");
        }
        if let Some(target_path) = request.output_markdown_path.as_ref() {
            if let Some(stem) = Path::new(target_path).file_stem().and_then(|value| value.to_str()) {
                if !stem.is_empty() {
                    cmd.env("OCRA_IMAGE_DIR_NAME", format!("{stem}-imgs"));
                }
            }
        }

        let mut child = cmd.spawn().map_err(|e| e.to_string())?;
        loop {
            if let Some(_status) = child.try_wait().map_err(|e| e.to_string())? {
                break;
            }
            if let Some(progress) = read_progress_file(&progress_file) {
                let pct = if progress.total > 0 {
                    (progress.page as f64 / progress.total as f64 * 100.0).min(99.0)
                } else {
                    0.0
                };
                let eta = if progress.page > 0 && progress.total > 0 {
                    let elapsed = start.elapsed().as_secs_f64();
                    let remaining = progress.total.saturating_sub(progress.page) as f64;
                    Some((elapsed / progress.page as f64 * remaining).round() as u64)
                } else {
                    None
                };
                let message = progress
                    .message
                    .unwrap_or_else(|| format!("페이지 {}/{}", progress.page, progress.total));
                emit_progress(
                    &app_handle,
                    "ocr",
                    &message,
                    pct.round() as u8,
                    start.elapsed().as_secs(),
                    eta,
                );
            } else {
                let elapsed = start.elapsed().as_secs_f64();
                let pct = (elapsed / expected_seconds * 90.0 + 5.0).min(90.0).max(5.0);
                let eta = (expected_seconds - elapsed).max(0.0) as u64;
                emit_progress(
                    &app_handle,
                    "ocr",
                    "OCR 실행 중",
                    pct.round() as u8,
                    start.elapsed().as_secs(),
                    Some(eta),
                );
            }
            std::thread::sleep(Duration::from_millis(500));
        }

        let output = child.wait_with_output().map_err(|e| e.to_string())?;

        if !output.status.success() {
            let stderr = String::from_utf8_lossy(&output.stderr);
            return Err(format!("OCR 실행 실패: {stderr}"));
        }

        emit_progress(
            &app_handle,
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

        let _ = fs::remove_file(&result_json_path);
        let _ = fs::remove_file(&progress_file);

        let mut markdown_path = script_result.markdown_path.clone();
        let mut markdown_text = script_result.markdown.clone();
        let mut result_output_dir = output_dir.clone();
        let warning = warning.or_else(|| script_result.warning.clone());

        if let Some(target_path) = request.output_markdown_path {
            let target_path = PathBuf::from(target_path);
            let image_dir_name = target_path
                .file_stem()
                .and_then(|value| value.to_str())
                .filter(|value| !value.is_empty())
                .map(|value| format!("{value}-imgs"));
            let target_dir = target_path
                .parent()
                .ok_or_else(|| "저장 위치가 올바르지 않습니다.".to_string())?
                .to_path_buf();
            copy_output_files(
                &output_dir,
                &target_dir,
                Path::new(&script_result.markdown_path),
                &target_path,
            )?;
            let content = read_markdown_from_path(&target_path)?;
            markdown_text = if let Some(image_dir_name) = image_dir_name {
                rewrite_image_dir(&content, &image_dir_name)
            } else {
                content
            };
            fs::write(&target_path, &markdown_text).map_err(|e| e.to_string())?;
            markdown_path = target_path.to_string_lossy().to_string();
            result_output_dir = target_dir;
        }

        emit_progress(
            &app_handle,
            "done",
            "완료",
            100,
            start.elapsed().as_secs(),
            Some(0),
        );
        Ok(ConvertResult {
            markdown_path,
            markdown: markdown_text,
            output_dir: result_output_dir.to_string_lossy().to_string(),
            warning,
        })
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
fn export_markdown_to_epub(request: ExportRequest) -> Result<(), String> {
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
    epub::markdown_to_epub(
        &markdown,
        Path::new(&request.output_epub_path),
        &title,
        base_dir.as_deref(),
        request.split_by_hr.unwrap_or(false),
    )
}

#[tauri::command]
fn load_markdown(path: String) -> Result<String, String> {
    read_markdown_from_path(Path::new(&path))
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_os::init())
        .invoke_handler(tauri::generate_handler![
            convert_pdf_to_markdown,
            export_markdown_to_epub,
            load_markdown
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
