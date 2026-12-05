<p align="center">
  <img src="assets/icon.jpg" alt="ChromaTex Lab DataHub" width="128" />
</p>

<p align="center">
  <img src="assets/header.jpg" alt="ChromaTex Lab DataHub" width="820" />
</p>

<h1 align="center">ChromaTex Lab DataHub</h1>

<p align="center">
  <strong>Self-hosted archive for standardized textile samples.</strong><br>
  Phones and a workstation camera submit the same scene record. The hub keeps the images, calibration, and review set on infrastructure you operate.
</p>

<p align="center">
  <a href="https://github.com/berkhangulerci-ux/chromatex-lab-mobile">Mobile Capture</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/berkhangulerci-ux/chromatex-lab/blob/main/calibration_target/v2/capture_target_v2_final_a4.pdf">A4 Calibration Target</a>
  &nbsp;·&nbsp;
  <a href="PRIVACY.md">Privacy</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/berkhangulerci-ux/chromatex-lab">ChromaTex Lab</a>
</p>

---

ChromaTex Lab DataHub is the Bring Your Own Server (BYOS) component of the ChromaTex Lab ecosystem. It receives captures from [ChromaTex Lab Mobile](https://github.com/berkhangulerci-ux/chromatex-lab-mobile) and from the workstation page, stores them with their scene metadata, and provides calibration, review, comparison, and export.

The software is free under the MIT license. There is no publisher-operated cloud. Records remain on the machine where you install the hub.

Python 3.10 or newer. The same entry point runs on Windows, macOS, and Linux.

## Install

```bash
git clone https://github.com/berkhangulerci-ux/chromatex-lab-datahub.git
cd chromatex-lab-datahub/dataset_hub
```

Windows:

```powershell
python -m pip install -r requirements.txt
python start_hub.py
```

macOS and Linux:

```bash
python3 -m pip install -r requirements.txt
python3 start_hub.py
```

`start_hub.ps1` and `start_hub.sh` call the same program.

Open the management interface at <http://localhost:8788>.

In the mobile app, set the hub address to `http://<this-computer>:8787`, using the address of the computer that is running the hub.

| Service | Port |
|---|---|
| Ingest API, used by capture clients | 8787 |
| Management interface | 8788 |

Closing the terminal stops the management interface. The ingest API keeps running.

## Calibration

Print the [A4 target (v2 FINAL, 600 DPI)](https://github.com/berkhangulerci-ux/chromatex-lab/blob/main/calibration_target/v2/capture_target_v2_final_a4.pdf) from the ChromaTex Lab repository at 100% scale on matte A4 paper. Measure the 18 patches on your own print with a spectrophotometer. Import the QTX file, or enter CIE L\*a\*b\* values, on the Calibration page.

The hub reads patch geometry from that published target. `dataset_hub/samples/example_patches.qtx` is a QTX layout specimen for the importer.

## Service installation

On Linux, the unit files in `dataset_hub/deploy/` start the API and the interface at boot. Set `WorkingDirectory` to your `dataset_hub` directory before enabling them.

On a graphical session, the tray controller is installed separately:

```bash
python -m pip install -r requirements-tray.txt
python hub_tray_app.py
```

When the hub is reachable beyond a network you administer, set the `HUB_API_KEY` environment variable and terminate TLS in front of ports 8787 and 8788.

## Ecosystem

| Module | Repository |
|---|---|
| Mobile capture (iOS and Android) | [chromatex-lab-mobile](https://github.com/berkhangulerci-ux/chromatex-lab-mobile) |
| A4 calibration target and ecosystem index | [chromatex-lab](https://github.com/berkhangulerci-ux/chromatex-lab) |
| This hub | [chromatex-lab-datahub](https://github.com/berkhangulerci-ux/chromatex-lab-datahub) |

---

## Türkçe

ChromaTex Lab DataHub, ChromaTex Lab ekosisteminin kendi sunucunuzda çalışan arşividir. [Mobil uygulama](https://github.com/berkhangulerci-ux/chromatex-lab-mobile) ve iş istasyonu kamerası aynı sahne kaydını bu hub’a yazar. Görüntüler, kalibrasyon ve inceleme kayıtları hub’ı kurduğunuz makinede kalır. Yayıncı tarafından işletilen bir bulut yoktur.

Python 3.10 veya daha yeni bir sürüm gerekir. Windows, macOS ve Linux için giriş komutu aynıdır.

```bash
git clone https://github.com/berkhangulerci-ux/chromatex-lab-datahub.git
cd chromatex-lab-datahub/dataset_hub
python -m pip install -r requirements.txt
python start_hub.py
```

macOS ve Linux üzerinde `python3` ve `./start_hub.sh` kullanın. Yönetim arayüzü <http://localhost:8788> adresindedir. Mobil uygulamadaki hub adresi, bu bilgisayarın ağ adresidir: `http://<bu-bilgisayar>:8787`.

| Hizmet | Kapı |
|---|---|
| Numune kabul API’si | 8787 |
| Yönetim arayüzü | 8788 |

Kalibrasyon kartı [ChromaTex Lab deposunda](https://github.com/berkhangulerci-ux/chromatex-lab/blob/main/calibration_target/v2/capture_target_v2_final_a4.pdf) yayımlanır. PDF’yi mat A4 kağıda %100 ölçekle basın. Kendi baskınızın 18 yamasını spektrofotometre ile ölçün. Ölçümleri Kalibrasyon sayfasından QTX dosyası veya CIE L\*a\*b\* değerleri olarak içeri alın. `dataset_hub/samples/example_patches.qtx`, içe aktarıcının kabul ettiği QTX düzenini gösterir.

Linux açılış birimleri `dataset_hub/deploy/` altındadır. `WorkingDirectory` değerini kendi kurulum dizininize göre düzenleyin. Grafik oturumda tepsi denetçisi `requirements-tray.txt` ile kurulur. Hub, yönettiğiniz ağın dışından erişilecekse `HUB_API_KEY` tanımlayın ve 8787 ile 8788 kapılarının önüne TLS koyun.
