# Privacy Policy — ChromaTex Lab DataHub

**Product:** ChromaTex Lab DataHub  
**Architecture:** Bring Your Own Server (BYOS)

This notice describes the hub software in this repository. The mobile application has its own policy: [Privacy Policy](https://berkhangulerci-ux.github.io/chromatex-lab-mobile/privacy-policy.html).

## 1. Who operates the hub

You do. ChromaTex Lab DataHub is installed on a computer or server that you choose. The publisher of this repository does not receive capture images, spectrophotometer readings, operator names, or sample records from your installation.

## 2. What the hub stores

On the machine where it runs, the hub stores:

- Scene images submitted by capture clients and by the workstation camera page
- Scene metadata entered with those images (operator label, fabric fields, device identity, calibration batch)
- Calibration batches and catalog values you create
- Derived review images produced from the originals

Those files remain in your installation directory.

## 3. Network

Capture clients send data only to the hub address configured in the app. Who can open ports 8787 and 8788 is determined by your network.

On a network you do not fully administer, set `HUB_API_KEY` and terminate TLS in front of the hub. The software does not provide a hosted certificate service.

## 4. Children

The hub is an industrial and scientific tool. It is not directed at children.

---

## Gizlilik — Türkçe

ChromaTex Lab DataHub, sizin kurduğunuz sunucuda çalışır. Bu deponun yayıncısı, kurulumunuzdaki görüntüleri, spektrofotometre ölçümlerini veya numune kayıtlarını almaz.

Hub, çalıştığı makinede çekim görüntülerini, bu görüntülerle gelen sahne bilgilerini, sizin oluşturduğunuz kalibrasyon ve katalog kayıtlarını ve inceleme için üretilen türev görüntüleri saklar.

İstemciler veriyi yalnızca uygulamada yazılı hub adresine gönderir. 8787 ve 8788 kapılarına kimlerin erişeceği sizin ağınıza bağlıdır. Yönetmediğiniz bir ağda `HUB_API_KEY` tanımlayın ve hub’ın önüne TLS koyun.

Mobil uygulamanın gizlilik metni: [Privacy Policy](https://berkhangulerci-ux.github.io/chromatex-lab-mobile/privacy-policy.html).
