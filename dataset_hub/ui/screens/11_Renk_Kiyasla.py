"""Spektrofotometresiz A↔B 18-Yama Renk Kıyaslama ve Go/No-Go Doğrulama Aracı."""

from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import pandas as pd
import streamlit as st

from color_match import (
    compare_pair_ab,
    compute_spectro_delta_e,
    delete_benchmark_entry,
    evaluate_benchmark,
    load_benchmark_entries,
    save_benchmark_entry,
)
from db import init_db
from hub_store import search_records

st.set_page_config(page_title="Renk Kıyasla (A↔B)", layout="wide")
from ui_chrome import apply_shared_ui_chrome, safe_dataframe, safe_scatter_chart  # noqa: E402

apply_shared_ui_chrome()
init_db()

CONF_BADGE = {
    "HIGH": ("green", "Yüksek Güven"),
    "MEDIUM": ("orange", "Orta Güven"),
    "LOW": ("red", "Düşük Güven"),
}

st.title("Renk Kıyasla (A ↔ B) & Spektro Go/No-Go")
st.caption(
    "Spektrofotometre referansı olmadan B çekiminin 18 renk yamasını A çekiminin 18 renk yamasına "
    "3×3 Ridge matrisiyle eşler, ortadaki kumaş farkını (ΔE00) hesaplar ve gerçek spektro ölçümüne karşı doğrular."
)

tab_cmp, tab_bench, tab_guide = st.tabs(
    ["A ↔ B Renk Kıyasla", "Go / No-Go Spektro Doğrulama", "Toplu CSV & Protokol"]
)

with tab_cmp:
    src_mode = st.segmented_control(
        "Görüntü kaynağı",
        ["Dosya yükle (JPEG / PNG / DNG)", "DataHub kayıtlarından seç"],
        default="Dosya yükle (JPEG / PNG / DNG)",
        key="cm_src_mode",
        label_visibility="collapsed",
    )

    src_a = None
    src_b = None
    name_a = ""
    name_b = ""

    if src_mode == "DataHub kayıtlarından seç":
        q = st.text_input(
            "Kayıt ara (operatör, parti veya ID)",
            placeholder="Örn. Berkhan veya P1234567-01",
            key="cm_hub_query",
        )
        hits = [h for h in search_records(q, limit=40) if h.get("image_path")]
        if len(hits) < 2:
            st.info("Kıyaslama için en az 2 kayıtlı görüntü gerekli.")
        else:
            lbls = {
                h["record_id"]: (
                    f"{h['record_id'][:8]} | {h.get('created_at', '')[:19]} | "
                    f"{h.get('operator') or '—'} | {h.get('fabric_color') or '-'} | {h.get('label') or '-'}"
                )
                for h in hits
            }
            ids = [h["record_id"] for h in hits]
            c_a, c_b = st.columns(2)
            with c_a:
                id_a = st.selectbox("Standart A (Referans)", ids, index=0, format_func=lambda r: lbls[r], key="cm_hub_a")
            with c_b:
                id_b = st.selectbox("Numune B (Test)", ids, index=min(1, len(ids) - 1), format_func=lambda r: lbls[r], key="cm_hub_b")
            rec_a = next(h for h in hits if h["record_id"] == id_a)
            rec_b = next(h for h in hits if h["record_id"] == id_b)
            src_a = Path(str(rec_a["image_path"]))
            src_b = Path(str(rec_b["image_path"]))
            name_a = f"{id_a[:8]} ({rec_a.get('fabric_color') or '-'})"
            name_b = f"{id_b[:8]} ({rec_b.get('fabric_color') or '-'})"
    else:
        c_a, c_b = st.columns(2)
        with c_a:
            up_a = st.file_uploader(
                "Standart A (Referans kumaş + A4 v2 kart)",
                type=["jpg", "jpeg", "png", "tif", "tiff", "dng"],
                key="cm_up_a",
            )
        with c_b:
            up_b = st.file_uploader(
                "Numune B (Karşılaştırılacak kumaş + A4 v2 kart)",
                type=["jpg", "jpeg", "png", "tif", "tiff", "dng"],
                key="cm_up_b",
            )
        if up_a is not None:
            src_a = up_a.getvalue()
            name_a = up_a.name
        if up_b is not None:
            src_b = up_b.getvalue()
            name_b = up_b.name

    run_btn = st.button(
        "A ↔ B Kıyasla",
        icon=":material/compare:",
        type="primary",
        disabled=(src_a is None or src_b is None),
        width="content",
    )

    if run_btn and src_a is not None and src_b is not None:
        with st.spinner("A4 v2 hedefi doğrultuluyor ve 18-yama B→A transferi hesaplanıyor…"):
            try:
                res = compare_pair_ab(src_a, src_b, filename_a=name_a, filename_b=name_b)
            except RuntimeError as exc:
                res = {"ok": False, "error": str(exc)}
        st.session_state["cm_last_result"] = {
            "res": res,
            "name_a": name_a,
            "name_b": name_b,
        }

    saved_state = st.session_state.get("cm_last_result")
    if saved_state:
        res = saved_state["res"]
        if not res.get("ok"):
            st.error(res.get("error") or "Kıyaslama başarısız")
        else:
            b_color, b_text = CONF_BADGE.get(res["confidence"], ("gray", res["confidence"]))
            st.markdown(
                f":{b_color}-badge[{b_text}]  "
                f"Ortak yama: **{res['patches_common']}/18** · "
                f"Ölçek farkı: **%{res['scale_diff_pct']:.1f}** · "
                f"Maks skew: **{res['skew_max']:.3f}** · "
                f"Kaynak: **{'Lineer RAW' if res['is_linear_raw'] else 'sRGB/JPEG'}**"
            )

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Kalibreli ΔE00 (B→A)", f"{res['delta_e00_cal']:.2f}", border=True)
            m2.metric("Ham ΔE00 (Kalibresiz)", f"{res['delta_e00_raw']:.2f}", border=True)
            m3.metric(
                "18-Yama Artık ΔE00",
                f"{res['patch_residual_mean']:.2f}",
                help="Ham: " + f"{res['patch_residual_raw_mean']:.2f} → Kalibreli medyan: {res['patch_residual_med']:.2f}",
                border=True,
            )
            m4.metric(
                "A↔B Işık Açısı Farkı",
                f"%{res['light_tilt_diff_pct']:.1f}",
                help="A ve B çekimlerinin beyaz kalibrasyon halkası 4 kenarı arasındaki ışık yönü farkı (kumaş deseninden bağımsızdır).",
                border=True,
            )

            msg_body = (
                f"**Yön:** {res['direction_tr']}  \n"
                f"`ΔL* {res['delta_L']:+.2f}` · `Δa* {res['delta_a']:+.2f}` · "
                f"`Δb* {res['delta_b']:+.2f}` · `ΔC* {res['delta_C']:+.2f}`"
            )
            if res["delta_e00_cal"] <= 1.0 and res["confidence"] != "LOW":
                st.success(msg_body, title=res["verdict_tr"])
            elif res["delta_e00_cal"] <= 2.0 and res["confidence"] != "LOW":
                st.info(msg_body, title=res["verdict_tr"])
            else:
                st.warning(msg_body, title=res["verdict_tr"])

            for blk in res.get("blockers") or []:
                st.error(blk, title="Ölçüm güven kapısı reddi")
            for wrn in res.get("warnings") or []:
                st.warning(wrn)

            im1, im2, im3 = st.columns([1, 1, 0.8], gap="medium")
            with im1:
                st.caption(f"Standart A — {saved_state['name_a']}")
                st.image(res["roi_a_pil"], width="stretch", alt="Standart A 100x100 ROI")
            with im2:
                st.caption(f"Numune B (A Uzayına Kalibre) — {saved_state['name_b']}")
                st.image(res["roi_b_cal_pil"], width="stretch", alt="Numune B Kalibre ROI")
            with im3:
                st.caption("Ortalama Renk Kartelası (Sol: A | Sağ: B)")
                st.image(res["swatch_pil"], width="stretch", alt="Renk kartelası A ve B")
                st.caption(f"A sRGB: `{res['srgb_a']}`  \nB kalibreli sRGB: `{res['srgb_b_cal']}`")

            with st.expander("18-Yama Transfer Detayı", expanded=False):
                safe_dataframe(res["patch_table"])

            st.divider()
            with st.form("cm_save_benchmark_form"):
                st.subheader("Go / No-Go Spektro Benchmark'a Ekle")
                pair_name = st.text_input(
                    "Çift adı / Kumaş kodu",
                    value=f"{saved_state['name_a']} vs {saved_state['name_b']}"[:80],
                )
                entry_mode = st.segmented_control(
                    "Spektro giriş tipi",
                    ["Doğrudan ΔE00 gir", "Spektro L*a*b* (A & B) gir"],
                    default="Doğrudan ΔE00 gir",
                    key="cm_spec_mode",
                )
                if entry_mode == "Spektro L*a*b* (A & B) gir":
                    sa_col, sb_col = st.columns(2)
                    with sa_col:
                        la = st.number_input("Spektro A L*", value=70.0, step=0.1)
                        aa = st.number_input("Spektro A a*", value=0.0, step=0.1)
                        ba = st.number_input("Spektro A b*", value=0.0, step=0.1)
                    with sb_col:
                        lb = st.number_input("Spektro B L*", value=70.0, step=0.1)
                        ab = st.number_input("Spektro B a*", value=0.0, step=0.1)
                        bb = st.number_input("Spektro B b*", value=0.0, step=0.1)
                    spec_de_input = compute_spectro_delta_e((la, aa, ba), (lb, ab, bb))
                else:
                    spec_de_input = st.number_input(
                        "Gerçek Spektrofotometre ΔE00 (A ↔ B)",
                        min_value=0.0,
                        max_value=100.0,
                        value=0.0,
                        step=0.05,
                    )
                note = st.text_input("Not (opsiyonel)", placeholder="Örn. D65/10° Datacolor, aynı parti 2 farklı top")
                save_bench = st.form_submit_button("Benchmark'a Kaydet", type="primary", width="content")

            if save_bench:
                save_benchmark_entry(
                    {
                        "pair_name": pair_name.strip() or "İsimsiz çift",
                        "source_a": saved_state["name_a"],
                        "source_b": saved_state["name_b"],
                        "camera_de00": res["delta_e00_cal"],
                        "raw_de00": res["delta_e00_raw"],
                        "spectro_de00": round(float(spec_de_input), 2),
                        "patch_residual_mean": res["patch_residual_mean"],
                        "light_tilt_diff_pct": res["light_tilt_diff_pct"],
                        "quad_spread_max": res["quad_spread_max"],
                        "confidence": res["confidence"],
                        "is_linear_raw": res["is_linear_raw"],
                        "note": note.strip(),
                    }
                )
                st.toast("Benchmark kaydı eklendi")
                st.rerun()

with tab_bench:
    entries = load_benchmark_entries()
    pass_th = st.number_input("Geçti/Kaldı ΔE00 eşiği", min_value=0.2, max_value=5.0, value=1.0, step=0.1, key="cm_pass_th")
    ev = evaluate_benchmark(entries, pass_threshold=float(pass_th))
    all_m = ev["all"]
    hi_m = ev["high_only"]

    if ev["verdict"] == "GO":
        st.success(ev["verdict_tr"], title="Karar: GO")
    elif ev["verdict"] == "CONDITIONAL_GO":
        st.warning(ev["verdict_tr"], title="Karar: KOŞULLU GO")
    elif ev["verdict"] == "NO_GO":
        st.error(ev["verdict_tr"], title="Karar: NO-GO")
    else:
        st.info(ev["verdict_tr"], title="Karar bekleniyor")

    bm1, bm2, bm3, bm4, bm5 = st.columns(5)
    bm1.metric("Toplam Çift", all_m["n"], border=True)
    bm2.metric("R² (Korelasyon)", f"{all_m['r2']:.3f}" if all_m["r2"] is not None else "—", border=True)
    bm3.metric("MAE (ΔE00)", f"{all_m['mae']:.2f}" if all_m["mae"] is not None else "—", border=True)
    bm4.metric(
        f"≤{pass_th:.1f} Uyum",
        f"%{all_m['pass_fail_agreement_pct']:.1f}" if all_m["pass_fail_agreement_pct"] is not None else "—",
        border=True,
    )
    bm5.metric(
        "Yüksek Güven MAE",
        f"{hi_m['mae']:.2f} (n={hi_m['n']})" if hi_m["mae"] is not None else f"— (n={hi_m['n']})",
        border=True,
    )

    if entries:
        df = pd.DataFrame(
            [
                {
                    "entry_id": e.get("entry_id", ""),
                    "pair_name": e.get("pair_name", ""),
                    "spectro_de00": e.get("spectro_de00"),
                    "camera_de00": e.get("camera_de00"),
                    "raw_de00": e.get("raw_de00"),
                    "error": e.get("error"),
                    "patch_residual_mean": e.get("patch_residual_mean"),
                    "confidence": e.get("confidence", ""),
                    "note": e.get("note", ""),
                }
                for e in entries
            ]
        )
        st.subheader("Spektro ΔE00 vs. Kamera ΔE00")
        safe_scatter_chart(df, x="spectro_de00", y="camera_de00", color="confidence")
        st.subheader("Kayıtlı Benchmark Çiftleri")
        safe_dataframe(df)

        dl1, dl2 = st.columns(2)
        with dl1:
            st.download_button(
                "JSON İndir",
                data=json.dumps({"evaluation": ev, "entries": entries}, ensure_ascii=False, indent=2),
                file_name="color_match_benchmark.json",
                mime="application/json",
                width="content",
            )
        with dl2:
            buf = io.StringIO()
            df.to_csv(buf, index=False)
            st.download_button(
                "CSV İndir",
                data=buf.getvalue(),
                file_name="color_match_benchmark.csv",
                mime="text/csv",
                width="content",
            )

        del_opts = [e["entry_id"] for e in entries if e.get("entry_id")]
        if del_opts:
            del_map = {e["entry_id"]: f"{e['entry_id']} — {e.get('pair_name', '')}" for e in entries if e.get("entry_id")}
            dc1, dc2 = st.columns([3, 1], vertical_alignment="bottom")
            with dc1:
                del_id = st.selectbox("Silinecek kayıt", del_opts, format_func=lambda k: del_map.get(k, k), key="cm_del_sel")
            with dc2:
                if st.button("Kaydı sil", width="stretch"):
                    delete_benchmark_entry(del_id)
                    st.toast("Kayıt silindi")
                    st.rerun()
    else:
        st.info("Henüz kaydedilmiş benchmark çifti yok. İlk sekmeden kıyaslama yapıp spektro ΔE00 değerini ekleyin.")

with tab_guide:
    st.subheader("Mağaza Öncesi Go / No-Go Doğrulama Protokolü")
    st.markdown(
        """
1. **Aynı ışık + aynı masa + A4 v2 kart:** Önce Standart A kumaşını, hemen ardından (aynı açı ve mesafede) Numune B kumaşını çekin. Mümkünse **12/14-bit DNG (RAW)** kullanın.
2. **En az 20–30 gerçek çift:** Farklı tonlardan (`ΔE00 ≈ 0.3 – 4.0`) çiftler seçip her birini fabrika spektrofotometresiyle ölçün.
3. **Kabul Eşikleri:**
   - **GO:** `R² ≥ 0.90` ve `MAE ≤ 0.70 ΔE00` → Hızlı renk eşleştirici / ön-kontrol uygulaması olarak güvenle yayınlanabilir.
   - **KOŞULLU GO:** `R² ≥ 0.80` ve `MAE ≤ 1.10 ΔE00` → Yalnızca RAW + açı/ışık kilidi ile yayınlanmalıdır.
   - **NO-GO:** `MAE > 1.10` → Profesyonel spektro alternatifi değil, yalnızca görsel destek aracı olabilir.
"""
    )

    sample_csv_buf = io.StringIO()
    writer = csv.writer(sample_csv_buf)
    writer.writerow(["pair_name", "path_a", "path_b", "spectro_de00"])
    writer.writerow(["Ekru_Parti1_vs_Parti2", "D:/ornek/A.dng", "D:/ornek/B.dng", "0.85"])
    st.download_button(
        "Örnek Toplu CSV Şablonu İndir",
        data=sample_csv_buf.getvalue(),
        file_name="color_match_pairs_template.csv",
        mime="text/csv",
        width="content",
    )

    st.code(
        "python dataset_hub/color_match.py --csv pairs.csv --out data/color_match_benchmarks/report.json",
        language="bash",
    )
