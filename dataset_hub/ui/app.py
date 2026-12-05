"""Dataset Hub — sol menü.

  streamlit run ui/app.py --server.port 8788
"""

from __future__ import annotations

import _path  # noqa: F401
import streamlit as st

pages = {
    "Günlük": [
        st.Page("screens/3_Galeri.py", title="Galeri", default=True, url_path="Galeri"),
        st.Page("screens/3b_Master_Galeri.py", title="Master Galeri", url_path="Master_Galeri"),
        st.Page("screens/4_Cekim_PC.py", title="PC çekim", url_path="Cekim_PC"),
        st.Page("screens/_Kayit_Detay.py", title="Kayıt detay", url_path="Kayit_Detay"),
    ],
    "Kurulum": [
        st.Page("screens/1_Kalibrasyon.py", title="Kalibrasyon", url_path="Kalibrasyon"),
        st.Page("screens/2_On_Tanimlar.py", title="Ön tanımlar", url_path="On_Tanimlar"),
    ],
    "Cihaz": [
        st.Page("screens/0_Tablet_APK.py", title="Tablet APK", url_path="Tablet_APK"),
        st.Page("screens/7_Cihazlar.py", title="Cihazlar", url_path="Cihazlar"),
    ],
    "Laboratuvar": [
        st.Page("screens/10_Ozet.py", title="Özet", url_path="Ozet"),
        st.Page("screens/8_Export.py", title="Dışa aktarma", url_path="Export"),
        st.Page("screens/6_Esikler.py", title="Eşikler", url_path="Esikler"),
        st.Page("screens/11_Renk_Kiyasla.py", title="Renk Kıyasla (A↔B)", url_path="Renk_Kiyasla"),
    ],
}

st.navigation(pages).run()
