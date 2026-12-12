use axum::body::Body;
use axum::extract::Request;
use axum::http::header::{
    ALLOW, CACHE_CONTROL, CONTENT_LENGTH, CONTENT_TYPE, ETAG, IF_NONE_MATCH, X_CONTENT_TYPE_OPTIONS,
};
use axum::http::{HeaderMap, HeaderValue, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use percent_encoding::percent_decode_str;

use super::ApiError;

struct Asset {
    bytes: &'static [u8],
    content_type: &'static str,
    etag: &'static str,
}

include!(concat!(env!("OUT_DIR"), "/embedded_webui.rs"));

pub(super) fn build_identity() -> &'static str {
    UI_BUILD_ID
}

pub(super) async fn serve(request: Request) -> Response {
    let path = request.uri().path();
    let name = match path {
        "/" => "index.html",
        "/favicon.svg" | "/_app/version.json" => &path[1..],
        _ if path.starts_with("/_app/immutable/") => &path[1..],
        _ if is_ui_path(path) => "200.html",
        _ => return ApiError::not_found().into_response(),
    };
    let Ok(index) = ASSETS.binary_search_by_key(&name, |(key, _)| *key) else {
        return ApiError::not_found().into_response();
    };
    if !matches!(*request.method(), Method::GET | Method::HEAD) {
        let mut response = ApiError::method_not_allowed().into_response();
        response
            .headers_mut()
            .insert(ALLOW, HeaderValue::from_static("GET, HEAD"));
        return response;
    }

    let asset = &ASSETS[index].1;
    let not_modified = matches_etag(request.headers(), asset.etag);
    let body = if not_modified || request.method() == Method::HEAD {
        Body::empty()
    } else {
        Body::from(asset.bytes)
    };
    let mut response = Response::new(body);
    let headers = response.headers_mut();
    headers.insert(ETAG, HeaderValue::from_static(asset.etag));
    let cache_control = if name.starts_with("_app/immutable/") {
        "public, max-age=31536000, immutable"
    } else {
        "no-cache"
    };
    headers.insert(CACHE_CONTROL, HeaderValue::from_static(cache_control));
    if not_modified {
        *response.status_mut() = StatusCode::NOT_MODIFIED;
    } else {
        headers.insert(CONTENT_TYPE, HeaderValue::from_static(asset.content_type));
        headers.insert(CONTENT_LENGTH, HeaderValue::from(asset.bytes.len()));
        headers.insert(X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    }
    response
}

fn is_ui_path(path: &str) -> bool {
    let path = path.trim_end_matches('/');
    UI_PATHS.iter().any(|pattern| {
        let mut segments = path.split('/');
        pattern.split('/').all(|part| {
            segments.next().is_some_and(|segment| {
                if part.starts_with(':') {
                    valid_parameter(segment)
                } else {
                    part == segment
                }
            })
        }) && segments.next().is_none()
    })
}

fn valid_parameter(segment: &str) -> bool {
    let Ok(value) = percent_decode_str(segment).decode_utf8() else {
        return false;
    };
    !matches!(value.as_ref(), "" | "." | "..")
        && !value.contains(['/', '\\'])
        && !value.chars().any(|ch| ch.is_ascii_control())
}

fn matches_etag(headers: &HeaderMap, etag: &str) -> bool {
    headers
        .get_all(IF_NONE_MATCH)
        .iter()
        .filter_map(|value| value.to_str().ok())
        .flat_map(|value| value.split(','))
        .map(str::trim)
        .any(|value| value == "*" || value.trim_start_matches("W/") == &etag[2..])
}
