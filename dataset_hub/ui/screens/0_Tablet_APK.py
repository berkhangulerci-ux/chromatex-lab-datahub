"""Boş tablet: tarayıcıdan son APK'yi indir."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

_UI = Path(__file__).resolve().parents[1]
_HUB = _UI.parent
for _p in (str(_HUB), str(_UI)):
    if _p in sys.path:
        sys.path.remove(_p)
sys.path.insert(0, str(_UI))
sys.path.insert(0, str(_HUB))

import streamlit as st
import streamlit.components.v1 as components

from apk_release import lan_download_url, resolve_latest_apk
from db import init_db

st.set_page_config(page_title="Tablet APK", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
init_db()


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        finally:
            s.close()
    except OSError:
        pass
    try:
        _, _, addrs = socket.gethostbyname_ex(socket.gethostname())
        for ip in addrs:
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


st.markdown(
    """
<style>
.apk-hero {
  background: linear-gradient(145deg, #1a2f28 0%, #2d4a3e 50%, #1e3a32 100%);
  color: #f4f7f5; padding: 2rem 1.8rem; border-radius: 14px; margin-bottom: 1.2rem;
}
.apk-hero h1 { margin: 0; font-size: 2rem; letter-spacing: -0.02em; }
.apk-hero p { margin: 0.5rem 0 0; opacity: 0.88; font-size: 1.05rem; max-width: 36rem; }
.apk-meta {
  font-family: 'IBM Plex Mono', ui-monospace, monospace;
  background: #f0f4f1; border: 1px solid #d5e0d8; border-radius: 10px;
  padding: 1rem 1.1rem; margin: 0.8rem 0 1.2rem;
}
.apk-meta .row { display: flex; gap: 1.5rem; flex-wrap: wrap; }
.apk-meta .k { font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.06em; color: #5a6b62; }
.apk-meta .v { font-size: 1.15rem; color: #1a2f28; font-weight: 500; }
.apk-cta a {
  display: inline-block; background: #2d6a4f; color: #fff !important; text-decoration: none;
  font-size: 1.25rem; font-weight: 700; padding: 0.95rem 1.6rem; border-radius: 10px;
}
.apk-cta a:hover { background: #1b4332; }
.apk-url {
  margin-top: 0.85rem; font-family: ui-monospace, monospace; font-size: 0.9rem;
  word-break: break-all; color: #334;
}
</style>
""",
    unsafe_allow_html=True,
)

st.markdown(
    """
<div class="apk-hero">
  <h1>Tablet APK</h1>
  <p>Boş tablette bu sayfayı açın, aşağıdaki düğmeyle son ChromaTex Lab APK’sını indirin ve kurun.</p>
</div>
""",
    unsafe_allow_html=True,
)

with st.spinner("Son sürüm kontrol ediliyor…"):
    info = resolve_latest_apk(refresh=True)

host = _lan_ip()
direct_url = lan_download_url(host)

if not info.ok:
    st.error(info.message)
    st.info(
        "GitHub Releases’ta APK yoksa veya erişilemiyorsa `releases/chromatex-lab-latest.apk` "
        "yerel kopyasını `publish_release.ps1` ile yayınlayın. Özel repo için sunucuda "
        "`GITHUB_TOKEN` (veya `GH_TOKEN`) tanımlayın."
    )
    st.stop()

mb = info.apk_size / (1024 * 1024) if info.apk_size else 0
src_label = "GitHub Releases" if info.source == "github" else "Yerel releases/ (GitHub yok/erişilemedi)"
safe_ver = "".join(
    c if c.isalnum() or c in "._-" else "_" for c in (info.version_name or "latest").strip()
) or "latest"
download_name = f"chromatex-lab-{safe_ver}.apk"

st.markdown(
    f"""
<div class="apk-meta">
  <div class="row">
    <div><div class="k">Sürüm</div><div class="v">{info.version_name}</div></div>
    <div><div class="k">version_code</div><div class="v">{info.version_code}</div></div>
    <div><div class="k">Etiket</div><div class="v">{info.tag or "—"}</div></div>
    <div><div class="k">Kaynak</div><div class="v">{src_label}</div></div>
    <div><div class="k">Boyut</div><div class="v">{mb:.1f} MB</div></div>
    <div><div class="k">Dosya adı</div><div class="v">{download_name}</div></div>
  </div>
</div>
""",
    unsafe_allow_html=True,
)

if info.source == "local":
    st.warning(info.message)
else:
    st.caption(info.message)

if info.notes:
    st.caption(info.notes)

# Big direct HTTP link — works in tablet browsers better than Streamlit download for large APKs
components.html(
    f"""
    <div class="apk-cta" style="font-family: system-ui, sans-serif;">
      <a href="{direct_url}" download="{download_name}">APK’yi indir ({info.version_name})</a>
      <div class="apk-url">Doğrudan adres: <a href="{direct_url}">{direct_url}</a></div>
    </div>
    <style>
      .apk-cta a {{
        display: inline-block; background: #2d6a4f; color: #fff !important; text-decoration: none;
        font-size: 1.35rem; font-weight: 700; padding: 1rem 1.7rem; border-radius: 10px;
      }}
      .apk-url {{ margin-top: 0.9rem; font-size: 0.95rem; word-break: break-all; }}
    </style>
    """,
    height=120,
)

st.markdown("**Kurulum (tablet)**")
st.markdown(
    """
1. Yukarıdaki **APK’yi indir** düğmesine dokunun (veya doğrudan API adresini açın).
2. İndirilen dosyayı açın → bilinmeyen kaynaklardan kuruluma izin verin.
3. Uygulamada Hub adresini `http://%s:8787` olarak ayarlayın.
"""
    % host
)

st.divider()
st.caption(
    f"Repo: `{info.github_repo}` · API indirme: `{direct_url}` · "
    f"UI: `http://{host}:8788/Tablet_APK`"
)
