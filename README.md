# SeatLedger

Robotik kulübünün atölyesinde son bir yer kaldı. İki kişi aynı anda kayıt düğmesine basarsa ne olur?

SeatLedger, ilk kaydı onaylıyor ve diğer kişiyi yedek listeye alıyor. Biri kaydını iptal ederse sıranın başındaki kişi otomatik olarak yerleşiyor. Başvuruların sırasını veritabanına hangi sırayla yazıldıkları belirliyor.

Proje Python, FastAPI ve SQLite kullanıyor.

## Bilgisayarda deneme

Python 3.14 ile proje klasöründe şu komutları çalıştırabilirsin.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py
```

[Örnek uygulama](demo.py) geçici bir veritabanı açıp 16 iş parçacığıyla 5 kişilik bir atölyeye 50 başvuru gönderiyor. Ardından bir başvuruyu tekrarlıyor ve kayıtlı bir kişinin kaydını iptal ediyor.

| İşlem | Kayıtlı | Yedek |
| --- | ---: | ---: |
| 50 başvuru geldi | 5 | 45 |
| Aynı başvuru tekrar gönderildi | 5 | 45 |
| Bir kişi kaydını iptal etti | 5 | 44 |

Son satırda kayıtlı kişi sayısı hâlâ 5. Boşalan yere ilk yedek geçti. Bu örnek kontenjanın aşılmadığını kontrol ediyor. Sunucunun saniyede kaç istek kaldıracağını ölçmüyor.

## API'yi kullanma

```sh
python -m uvicorn seatledger.api:app
```

[API sayfasını](http://127.0.0.1:8000/docs) açabilir veya ikinci bir terminalde aşağıdaki örneği deneyebilirsin. Örnek boş bir veritabanıyla başlıyor. Daha önce kayıt eklediysen komutlardaki numaraları sunucunun döndürdüğü kimliklerle değiştir.

```sh
base=http://127.0.0.1:8000
curl -s "$base/events" -H 'Content-Type: application/json' -d '{"name":"Robotik Atölyesi","capacity":1}'

for kisi in ada mert ada; do
  curl -s "$base/events/1/registrations" -H 'Content-Type: application/json' \
    -H "Idempotency-Key: atolye-$kisi" -d "{\"participant\":\"$kisi\"}"
done

curl -s -X DELETE "$base/registrations/1"
curl -s "$base/registrations/2"
curl -s "$base/events/1"
```

Ada kaydoluyor, Mert yedekte kalıyor. Ada'nın ikinci isteği yeni bir kayıt açmıyor. Ada kaydını iptal edince Mert'in durumu `waiting` yerine `confirmed` oluyor.

## Aynı istek iki kez gelirse

Kayıt tamamlanıp yanıt telefona ulaşmadan bağlantı kesilebilir. İstemci aynı etkinlik, katılımcı ve `Idempotency-Key` ile tekrar denediğinde API ilk yanıtı geri gönderiyor. Anahtar farklı bir başvuruda kullanılırsa `409` hatası dönüyor.

İlk yanıt ile güncel durum farklı olabilir. Örneğin Mert yedekten asıl listeye geçtikten sonra ilk başvurusunu tekrarlarsa yine ilk yanıtını alır. Güncel durum için `GET /registrations/2` kullanılır. İptalden sonra yeniden başvurmak için yeni bir anahtar gerekir.

## Son yer nasıl korunuyor?

[Veritabanı kodunda](seatledger/store.py) kontenjana bakmadan önce `BEGIN IMMEDIATE` ile yazma işlemi başlıyor. Böylece iki başvuru aynı boş yeri kullanamıyor. İptal ve yedekten yerleştirme de aynı işlem içinde yapılıyor.

SQLite aynı anda tek bir yazara izin verdiği için farklı etkinliklerin kayıtları da birbirini bekleyebilir. Projede kullanıcı girişi ve yetki kontrolü yok. Yerel denemelerde örnek katılımcı kodları kullan.

```sh
python -m pytest -q
```

[Eşzamanlı kayıt ve iptal testleri](tests/test_api.py) · [API kodu](seatledger/api.py) · [AWS'nin tekrarlanan isteklerle ilgili yazısı](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)
