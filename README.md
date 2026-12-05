<p align="center">
  <img src="assets/icon.jpg" alt="ChromaTex Lab DataHub" width="128" />
</p>

<p align="center">
  <img src="assets/header.jpg" alt="ChromaTex Lab DataHub" width="820" />
</p>

<h1 align="center">ChromaTex Lab DataHub</h1>

<p align="center">
  <strong>Kendi sunucunu kur. Fotoğraflar sende kalır.</strong><br>
  Bring your own server for textile sample capture.
</p>

<p align="center">
  <a href="https://github.com/berkhangulerci-ux/chromatex-lab-mobile">Mobil uygulama</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/berkhangulerci-ux/chromatex-lab/blob/main/calibration_target/v2/capture_target_v2_final_a4.pdf">A4 kalibrasyon kartı</a>
  &nbsp;·&nbsp;
  <a href="PRIVACY.md">Gizlilik</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/berkhangulerci-ux/chromatex-lab">ChromaTex Lab</a>
</p>

Ücretsiz ve açık kaynak (MIT). Telefonla çekilen kumaş numunelerini tek bir bilgisayarda toplar. Bulut hesabı yok. Kurduğun makine senin sunucundur.

Windows, macOS ve Linux üzerinde aynı komutla çalışır. Python 3.10 veya daha yeni sürüm yeter.

## Kurulum

Depoyu indir:

```bash
git clone https://github.com/berkhangulerci-ux/chromatex-lab-datahub.git
cd chromatex-lab-datahub/dataset_hub
```

Paketleri kur ve hub'ı başlat.

Windows:

```powershell
python -m pip install -r requirements.txt
python start_hub.py
```

macOS ve Linux:

```bash
python3 -m pip install -r requirements.txt
python3 start_hub.py
```

Aynı iş için Windows'ta `start_hub.ps1`, macOS ve Linux'ta `./start_hub.sh` de kullanılır.

Tarayıcıda yönetim ekranını aç: <http://localhost:8788>

Telefonların bağlanacağı adres, bu bilgisayarın yerel ağ adresidir: `http://<bu-bilgisayar>:8787`. Adresi mobil uygulamada Ayarlar bölümüne yaz.

İki kapı vardır:

| Ne | Kapı |
|---|---|
| Telefonların gönderdiği numuneler | 8787 |
| Yönetim ekranı | 8788 |

Pencereyi kapatmak yönetim ekranını durdurur. Numune alma servisi çalışmaya devam eder.

## Kalibrasyon kartı

Kart bu depoda yok. Tek kopyası [ChromaTex Lab](https://github.com/berkhangulerci-ux/chromatex-lab/blob/main/calibration_target/v2/capture_target_v2_final_a4.pdf) deposundadır. A4 mat kağıda %100 ölçekle bas, kendi kartını ölç, sonra hub'da Kalibrasyon sayfasından QTX veya Lab değerlerini içeri al.

Hub, yama yerlerini o depodaki geometri dosyasından okur. Buraya ikinci bir kopya konmaz.

`samples/example_patches.qtx` yalnızca içe aktarmayı denemek için uydurulmuş bir örnektir.

## İsteğe bağlı

Masaüstü simgesi (tepsi) sunucuda gerekmez. Grafik oturumda istersen:

```bash
python -m pip install -r requirements-tray.txt
python hub_tray_app.py
```

Linux'ta makine açılınca kendiliğinden başlaması için `dataset_hub/deploy/` içindeki örnek birim dosyalarını kendi klasör yoluna göre düzelt.

Güvendiğin bir ağın dışına açacaksan `HUB_API_KEY` ortam değişkenini tanımla ve bağlantının önüne HTTPS koy.

## Bu depoda olmayanlar

Kalibrasyon kartı, fabrika ölçümü, numune fotoğrafı ve hazır veritabanı yoktur. Kart [chromatex-lab](https://github.com/berkhangulerci-ux/chromatex-lab) içindedir. Mobil uygulama [chromatex-lab-mobile](https://github.com/berkhangulerci-ux/chromatex-lab-mobile) içindedir.

## English

Free, MIT-licensed Bring Your Own Server hub. Install Python 3.10+, clone this repository, then from `dataset_hub` run `python -m pip install -r requirements.txt` and `python start_hub.py` (or `python3` / `./start_hub.sh`). Open `http://localhost:8788`. Point the mobile app at `http://<this-computer>:8787`. The printable card stays in the umbrella repository; this repo does not copy it. Measure your own card and import those readings. No sample library is included.
