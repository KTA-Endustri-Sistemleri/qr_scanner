# Tasarım Dokümanı: Uzaktan Kilit Kaldırma ve Kilit Denetim Kaydı (`QR Scan Lock Log`)

**Tarih:** 2026-12-14  
**Kapsam:** `qr_scanner` (Frappe / ERPNext uygulaması + Vue 3 / TypeScript / Pinia arayüzü)

---

## 1. Amaç ve Gerekçe (Intent & Why)

Sahadaki terminal kullanıcıları, kilit ekranında girilen ortak şifreyi öğrenerek mükerrer barkod okuttuklarında kendi ekranlarının kilidini açmaya başlamıştır. Bu durum mükerrer okutma kontrolünü işlevsiz hale getirmektedir.

Bu değişiklikle:
- Şifreyle kilit açma mekanizması hem arayüzden hem de sunucu tarafından tamamen kaldırılacaktır.
- Kilitlenen bir kullanıcının kilidi yalnızca yetkili bir kullanıcı (`QR Scanner Manager` veya `System Manager`) tarafından `qr_scanner_locked_users` sayfasından kaldırılabilecektir.
- Kimin ne zaman kilitlendiği, kimin ne zaman kilidi açtığı ve kilidin **Arka Arkaya Okutma** (`Consecutive`) mı yoksa **Geçmiş Kayıt Tekrarı** (`Historical`) yüzünden mi oluştuğu kalıcı bir denetim tablosunda (`QR Scan Lock Log`) tutulacaktır.

---

## 2. Hedefler, Kapsam Dışı ve Anti-Hedefler

### Hedefler (Goals)
- Kilit ekranındaki şifre formunu, `verify_unlock_password` / `_get_settings_password` API yolunu, `QR Scan Settings.unlock_password` alanını ve `site_config.qr_scanner_unlock_password` fallback'ini tamamen kaldırmak.
- Yeni `QR Scan Lock Log` DocType'ını hem aktif kilit durumunun hem de kilit/kilit-açma geçmişinin tek kaynağı (Single Source of Truth) yapmak.
- Mükerrer barkod okutmalarını `Consecutive` (Arka Arkaya Okutma) ve `Historical` (Geçmiş Kayıt Tekrarı) olarak sınıflandırıp ilk okutma bağlamını (`original_scan_time`, `original_scanned_by`) kaydetmek.
- `create_scan` içinde `QR Scan Settings.lock_on_duplicate` ayarını sunucu tarafında gerçekten uygulamak ve `create_scan` çağrısını `QR Scanner User`, `QR Scanner Manager`, `System Manager` rolleriyle sınırlandırmak.
- Operatör kilit ekranını (`LockDialog.vue`) detaylı, salt-okunur bekleme ekranına dönüştürmek (WebSocket `qr_unlock_remote` + 5 sn salt-okunur polling yedeği + salt-okunur "Durumu Kontrol Et" butonu).
- Yönetici sayfasını (`qr_scanner_locked_users`) iki sekmeli panele dönüştürmek: **Aktif Kilitliler** (tekrar tipi rozeti, barkod, kilit zamanı, ilk okutma bilgisi; `Consecutive`/`Legacy` için tek tık, `Historical` için onay penceresi) + **Kilit Geçmişi** sekmesi; ayrıca Workspace'e `QR Scan Lock Log` kısayolu eklemek.
- Güncelleme anında `User.custom_qr_locked = 1` olan mevcut kullanıcıları tek seferlik post-migrate patch'i ile `QR Scan Lock Log` (`status = "Locked"`, `duplicate_type = "Legacy"`) kayıtlarına taşımak.

### Kapsam Dışı (Non-Goals)
- `QR Scan Record` üzerindeki mevcut miras alanları (`is_duplicate`, `status`, `metadata`, `device_id`) silmek veya şemayı kırmak (mevcut yapı korunur; `QR Scan Lock Log.duplicate_qr_code` üzerinden `QR Scan Record` kaydına `Link` kurulur).
- Yetkili rollerin (`QR Scanner Manager`, `System Manager`) kendi kilitlerini `remote_unlock` ile açmasını engellemek (rol kontrolü ve denetim kaydı yeterlidir).
- Yöneticiden kilit açarken zorunlu açıklama/sebep metni almak.
- 33 karakter doğrulaması, USB wedge giriş akışı ve kart içi loading/success/warning overlay mekanizmasını değiştirmek.

### Anti-Hedefler (Anti-Goals)
- Backend'de herhangi bir şifreyle kilit açma arka kapısı bırakmak.
- Operatörün buton, API çağrısı, önbellek temizleme veya sayfa yenileme ile kendi kilidini açabilmesi.
- `QR Scanner Manager` rolünün denetim kayıtlarını sonradan değiştirebilmesi veya silebilmesi.
- WebSocket bağlantısı kopan bir terminalde, yönetici kilidi açtığı halde operatörün kırmızı ekranda takılı kalması.
- `User.custom_qr_locked` ile `QR Scan Lock Log` arasında çift kaynak senkronizasyon hatası oluşması.

---

## 3. Kısıtlar (Constraints)

- **Teknoloji Yığını:** Frappe Framework / ERPNext (`qr_scanner` uygulaması), Python 3, Vue 3 + TypeScript + Pinia (`qr_scanner.bundle.ts`, `qr_scanner_locked_users.bundle.ts`).
- **Kod Formatı:** `pyproject.toml` gereğince `ruff` (satır uzunluğu 110, çift tırnak, tab girintileme).
- **Tekillik Modeli:** `QR Scan Record` `autoname: "field:qr_code"` ve DB `UNIQUE` indeks kullanır; mükerrer barkod `QR Scan Record` tablosuna hiçbir zaman ikinci kez eklenmez.
- **Race Condition Yönetimi:** Eşzamanlı aynı barkod taramalarında oluşan `frappe.UniqueValidationError` yakalandığında `frappe.db.rollback()` çağrıldıktan sonra sınıflandırma ve `QR Scan Lock Log` kaydı yeni transaction içinde güvenle yazılıp `frappe.db.commit()` edilmelidir.

---

## 4. Değerlendirilen Yaklaşımlar (Approaches)

1. **Yaklaşım 1 — Tek Kaynak olarak `QR Scan Lock Log` *(Seçilen)***  
   Aktif kilit durumu ve tüm kilit/kilit-açma geçmişi tek DocType'ta (`(locked_user, status)` bileşik indeksli) tutulur. `create_scan`, `get_client_settings` ve `get_lock_status` doğrudan `QR Scan Lock Log` üzerinde `status = "Locked"` kaydını sorgular; `qr_scanner_locked_users` doğrudan bu kayıtları listeler. Mevcut `User.custom_qr_locked = 1` kayıtları tek seferlik patch ile taşınır ve artık `User.custom_qr_locked` kullanılmaz.  
   - **Artısı:** Aktif kilit ile denetim kaydı arasında tutarsızlık ("kilitli ama logu yok" veya "log açık ama kilit kalkmış") oluşması yapısal olarak imkânsızdır.  
   - **Eksisi:** Mevcut `custom_qr_locked` tabanlı testlerin yeni modele uyarlanması gerekir.

2. **Yaklaşım 2 — Hibrit (`User.custom_qr_locked` + `QR Scan Lock Log`) *(Reddedilen)***  
   `User.custom_qr_locked` kilit bayrağı olarak kalır; `create_scan` ve `remote_unlock` hem bayrağı hem log tablosunu birlikte günceller.  
   - **Reddetme Gerekçesi:** Aynı durumun iki ayrı tabloda tutulması elle müdahale veya kısmi hata anlarında tutarsızlık riski doğurur ve listeleme tarafında ek birleştirme/fallback mantığı gerektirir.

3. **Elenen Zayıf Seçenek — `QR Scan Record` içine Child Table Eklemek**  
   - **Eleme Gerekçesi:** Aynı barkod farklı zamanlarda birden çok kilit üretebilir; kullanıcı ve tarih bazlı denetim filtrelemesi/raporlaması üst-düzey ayrı bir DocType'ta çok daha temiz ve hızlıdır.

---

## 5. Kararlaştırılan Tasarım Detayları

### 5.1 Yeni DocType: `QR Scan Lock Log`
- **Konum:** `qr_scanner/qr_scanner/doctype/qr_scan_lock_log/`
- **Özellikler:** `module: "QR Scanner"`, `autoname: "format:QRLOCK-{YYYY}-{#####}"`, `allow_rename: 0`, `track_changes: 0`, `sort_field: "locked_at"`, `sort_order: "DESC"`.
- **Alanlar:**
  - `locked_user` (`Link` → `User`, `reqd: 1`, `in_list_view: 1`, `in_standard_filter: 1`, `index: 1`, `read_only: 1`)
  - `status` (`Select`: `"Locked\nUnlocked"`, `default: "Locked"`, `reqd: 1`, `in_list_view: 1`, `in_standard_filter: 1`, `index: 1`, `read_only: 1`)
  - `locked_at` (`Datetime`, `default: "Now"`, `reqd: 1`, `in_list_view: 1`, `read_only: 1`)
  - `duplicate_type` (`Select`: `"Consecutive\nHistorical\nLegacy"`, `reqd: 1`, `in_list_view: 1`, `in_standard_filter: 1`, `read_only: 1`)
  - `duplicate_qr_code` (`Link` → `QR Scan Record`, `in_list_view: 1`, `in_standard_filter: 1`, `read_only: 1` — `Legacy` migrasyon kayıtları için boş olabilir)
  - `original_scan_time` (`Datetime`, `read_only: 1`)
  - `original_scanned_by` (`Link` → `User`, `read_only: 1`)
  - `device_label` (`Data`, `read_only: 1`)
  - `ip_address` (`Data`, `read_only: 1`)
  - `unlocked_by` (`Link` → `User`, `in_list_view: 1`, `in_standard_filter: 1`, `read_only: 1`)
  - `unlocked_at` (`Datetime`, `in_list_view: 1`, `read_only: 1`)
- **Veritabanı İndeksi:** `qr_scan_lock_log.py` içinde `on_doctype_update()` ile `(locked_user, status)` üzerinde bileşik indeks (`frappe.db.add_index("QR Scan Lock Log", ["locked_user", "status"])`) tanımlanır.
- **Yetkiler (Permissions):**
  - `QR Scanner Manager`: `read: 1`, `write: 0`, `create: 0`, `delete: 0` (yalnızca okuma; loglar değiştirilemez/silinemez).
  - `System Manager`: `read: 1`, `write: 0`, `create: 0`, `delete: 1` (denetim kayıtları elle değiştirilemez; gerekirse yalnızca sistem yöneticisi temizlik yapabilir).
  - `QR Scanner User`: doğrudan DocType erişimi verilmez; kullanıcı kendi aktif kilit bilgisini sadece whitelisted API üzerinden alır.

### 5.2 `QR Scan Settings` Değişiklikleri
- **Kaldırılan alan:** `unlock_password` (`Password`) ve `sec_lock` açıklamasındaki şifre vurgusu.
- **Korunan alan:** `lock_on_duplicate` (`Check`, `default: 1`).
- **Eklenen alan:** `consecutive_window_sec` (`Int`, `default: "60"`, etiket: `Consecutive Scan Window (sec)`, açıklama: *"Aynı kullanıcının en son taradığı barkodu bu süre içinde tekrar okutması 'Arka Arkaya Okutma' sayılır (0 veya negatif: süre sınırı yok)."*).
- `get_cached_settings()` (`qr_scan_settings.py`), `get_client_settings()` (`api.py`) ve `_ensure_settings_defaults()` (`install.py`) `consecutive_window_sec` varsayılanını (`60`) içerir.

### 5.3 Arka Arkaya vs. Geçmiş Kayıt Sınıflandırması
`api.py` içinde yardımcı fonksiyon (`_classify_duplicate(qr_code: str, current_user: str, window_sec: int)`):
1. Mevcut `QR Scan Record` kaydından (`name = qr_code`) `scanned_by`, `scan_time`, `creation` okunur (`original_scan_time = scan_time or creation`).
2. `current_user` için en son başarılı `QR Scan Record` kaydı (`filters={"scanned_by": current_user}`, `fields=["name", "creation", "scan_time"]`, `order_by="creation desc"`, `limit=1`) çekilir.
3. Sınıflandırma kuralı:
   - `original_scanned_by == current_user` **VE** kullanıcının en son kaydı `name == qr_code` ise **VE** (`window_sec <= 0` **VEYA** `0 <= (now_datetime() - original_scan_time).total_seconds() <= window_sec`) → **`"Consecutive"`**.
   - Diğer tüm durumlarda (farklı kullanıcı ilk kez okuttuysa, araya başka barkod girdiyse veya süre eşiği aşıldıysa) → **`"Historical"`**.

### 5.4 Backend API (`qr_scanner/api.py`)
- **Tamamen Kaldırılanlar:** `verify_unlock_password`, `_get_settings_password` ve `site_config.qr_scanner_unlock_password` okuması.
- **Rol Kontrolü Yardımcıları:**
  - Tarama rolleri: `{"QR Scanner User", "QR Scanner Manager", "System Manager"}`
  - Yönetici rolleri: `{"QR Scanner Manager", "System Manager"}`
  - `create_scan`, tarama rollerinden birine sahip olmayan kullanıcılar için `frappe.throw(..., frappe.PermissionError)` fırlatır.
- **`_get_active_lock(user)` ve `_serialize_lock_info(lock_doc_or_dict)`:**
  - `QR Scan Lock Log` içinden `locked_user = user` ve `status = "Locked"` olan en güncel kaydı (`order_by="locked_at desc"`, `limit=1`) getirir.
  - Dönen `lock_info` yapısı: `name`, `locked_user`, `locked_at`, `duplicate_type`, `duplicate_qr_code`, `original_scan_time`, `original_scanned_by`, `original_scanned_by_full_name`.
- **`get_client_settings()`:**
  - Cache'li ayarları döner; `server_locked: bool(active_lock)` ve `lock_info: active_lock` alanlarını ekler.
- **`get_lock_status()` *(Yeni Whitelisted Endpoint)*:**
  - Tarama veya yönetici rollerine sahip oturum açmış kullanıcı yalnızca **kendi** (`frappe.session.user`) aktif kilit durumunu sorgular (`{"locked": bool, "lock_info": dict | None}`). Yalnızca salt-okunur sorgudur, DB'de hiçbir değişiklik yapmaz.
- **`create_scan(...)`:**
  1. Rol ve 33 karakter doğrulaması yapar.
  2. Aktif `QR Scan Lock Log` (`status="Locked"`) kontrolü yapar; varsa `{"ok": False, "created": False, "reason": "already_locked", "msg": ..., "lock_info": ...}` döner.
  3. Mükerrer kontrolü (`frappe.db.exists("QR Scan Record", {"qr_code": qr_code})`) veya insert sırasında `frappe.UniqueValidationError` yakalandığında (race condition durumunda önce `frappe.db.rollback()`):
     - Ayarlardan `lock_on_duplicate` ve `consecutive_window_sec` okunur.
     - `lock_on_duplicate` açıksa (`1`): `_classify_duplicate` çalıştırılır, `QR Scan Lock Log` (`status="Locked"`, `locked_at=now_datetime()`, `device_label=client_meta.get("device_label")`, `ip_address`) kaydı `insert(ignore_permissions=True)` + `frappe.db.commit()` ile yazılır; `qr_lock_updated` realtime eventi yayınlanır; yanıt: `{"ok": True, "created": False, "reason": "duplicate", "locked": True, "lock_info": ...}`.
     - `lock_on_duplicate` kapalıysa (`0`): kilit kaydı açılmaz; yanıt: `{"ok": True, "created": False, "reason": "duplicate", "locked": False}`.
- **`get_locked_users()`:**
  - Yalnızca yönetici rolleri erişebilir (aksi halde `[]` veya yetki hatası — mevcut arayüzle uyumlu şekilde yetkisizde `[]` döner).
  - `QR Scan Lock Log` (`status="Locked"`, `order_by="locked_at desc"`) kayıtlarını döner; kullanıcı tam adlarını (`locked_user_full_name`, `original_scanned_by_full_name`) `User` tablosundan tek toplu sorguyla eşleştirir. Aynı kullanıcı için birden fazla açık kayıt olsa bile her biri listelenir (normal akışta kullanıcı başına en fazla 1 açık kayıt oluşur).
- **`get_lock_history(limit: int = 50)` *(Yeni Whitelisted Endpoint)*:**
  - Yalnızca yönetici rolleri erişebilir (yetkisizde `[]`).
  - `limit` `1..200` aralığına sınırlandırılır.
  - Tüm `QR Scan Lock Log` kayıtlarını (`order_by="locked_at desc"`, `limit_page_length=limit`) kullanıcı tam adlarıyla (`locked_user_full_name`, `unlocked_by_full_name`, `original_scanned_by_full_name`) birlikte döner.
- **`remote_unlock(target_user: str, lock_name: str | None = None)`:**
  - Yalnızca `QR Scanner Manager` veya `System Manager` erişebilir (yetkili kendi kilidini de açabilir).
  - `target_user` için `status = "Locked"` olan açık `QR Scan Lock Log` kayıtlarını (varsa `lock_name` dahil tüm açık kayıtları) bulur. Açık kayıt yoksa `{"ok": False, "msg": _("No active lock found for this user.")}` döner.
  - Her açık kayıt için `status = "Unlocked"`, `unlocked_by = frappe.session.user`, `unlocked_at = now_datetime()` değerlerini yazar (`ignore_permissions=True`) ve `frappe.db.commit()` çağırır.
  - `frappe.publish_realtime(event="qr_unlock_remote", message={"user": target_user, "status": "unlocked"}, user=target_user)` ve yönetici listesinin anında güncellenmesi için `frappe.publish_realtime(event="qr_lock_updated", message={"user": target_user, "status": "unlocked"})` yayınlar.

### 5.5 Migration ve `install.py`
- **Post-Migrate Patch (`qr_scanner/patches/migrate_user_locks_to_lock_log.py`):**
  - `patches.txt` `[post_model_sync]` altına eklenir.
  - `tabUser` içinde `custom_qr_locked` sütunu mevcutsa, `custom_qr_locked = 1` olan ve halihazırda `status = "Locked"` `QR Scan Lock Log` kaydı bulunmayan kullanıcılar için `duplicate_type = "Legacy"`, `duplicate_qr_code = None`, `locked_at = now_datetime()` ile `QR Scan Lock Log` kaydı oluşturur ve `custom_qr_locked` değerini `0` yapar.
- **`install.py` Güncellemeleri:**
  - `_reload_all()` içinde `qr_scan_lock_log` DocType ve `qr_scanner_locked_users` Page de reload listesine eklenir.
  - `_ensure_custom_fields()` içinden `custom_qr_locked` oluşturma kodu kaldırılır (mevcut DB sütunu geriye dönük veri kaybı olmaması için drop edilmez, yalnızca kullanılmaz).
  - `_ensure_settings_defaults()` içine `"consecutive_window_sec": 60` eklenir.
  - `_import_workspace_json()` içindeki dosya yolu `frappe.get_app_path("qr_scanner", "qr_scanner", "workspace", "qr_scanner", "qr_scanner.json")` olarak düzeltilir.

### 5.6 Operatör Kilit Ekranı (`LockDialog.vue` & `stores/qrScanner.ts`)
- **Kaldırılanlar:** Şifre inputu, "Unlock" submit formu, `unlock()` action'ı, `lockBusy`, `lockError`, `unlockWatchdog`.
- **Görünüm (Detaylı Salt-Okunur Bekleme Ekranı):**

```text
+----------------------------------------------------------+
|                    ERİŞİM KİLİTLENDİ                     |
|  Mükerrer barkod okutulduğu için tarama durduruldu.      |
|                                                          |
|  [ Tekrar Tipi: Arka Arkaya Okutma / Geçmiş Kayıt ]      |
|  Barkod      : ABC123...XYZ890                           |
|  Kilitlenme  : 14.12.2026 14:05:12                       |
|                                                          |
|  Kilidin kaldırılması için yetkilinize bildirin.         |
|                                                          |
|          [ Durumu Kontrol Et ]  (salt-okunur)            |
|  Son kontrol: Kilit hâlâ aktif — yönetici onayı bekleniyor|
+----------------------------------------------------------+
```

- **Kilit Açılma Algılama Akışı:**
  - `engageLock(lockInfo)` aktif olduğunda yalnızca okuma amaçlı 5 saniyelik polling (`get_lock_status`) başlatılır; kilit açıldığında (`!res.locked`) polling durdurulur ve `releaseLock()` çağrılır.
  - `frappe.realtime.on("qr_unlock_remote", ...)` sinyali geldiğinde anında `releaseLock()` tetiklenir ve polling durdurulur.
  - "Durumu Kontrol Et" butonu anlık olarak `get_lock_status` çağırır: kilit devam ediyorsa kullanıcıya *"Kilit hâlâ aktif. Yetkili onayı bekleniyor."* durum mesajı gösterilir; yönetici açtıysa kilit kapanır ve tarama input'una odaklanılır.
  - `dispose()` çağrıldığında tüm timer'lar, polling interval'ı ve `frappe.realtime.off("qr_unlock_remote", ...)` temizlenir.
  - `submitCode()` içinde `m.reason === "duplicate"` geldiğinde: `m.locked` (veya geriye dönük `CFG.lock_on_duplicate`) true ise `engageLock(m.lock_info)` çağrılır; `m.locked === false` ise kilit ekranı açılmaz, kırmızı uyarı gösterilip idle'a dönülür.

### 5.7 Yönetici Ekranı (`qr_scanner_locked_users/App.vue`) ve Workspace
- **Görünüm Düzeni:**

```text
+-------------------------------------------------------------------+
| [ Aktif Kilitliler (2) ]  [ Kilit Geçmişi ]      [ Tüm Kayıtlar ↗]|
+-------------------------------------------------------------------+
| Ahmet Yılmaz (ahmet@...)      [● Geçmiş Kayıt Tekrarı]            |
| QR: 123456...0123  | Kilit: 14:05:12                              |
| İlk Okutma: 11.12.2026 09:15 — Mehmet Demir        [Kilidi Kaldır]|
+-------------------------------------------------------------------+
| Ayşe Kaya (ayse@...)          [● Arka Arkaya Okutma]              |
| QR: 987654...4321  | Kilit: 14:07:03                              |
| İlk Okutma: 14.12.2026 14:06:59 — Ayşe Kaya        [Kilidi Kaldır]|
+-------------------------------------------------------------------+
```

- **Kilit Kaldırma Etkileşimi:**
  - `Consecutive` (Arka Arkaya Okutma) ve `Legacy` kayıtlarında "Kilidi Kaldır" butonu tek tıkla `remote_unlock` çağırır.
  - `Historical` (Geçmiş Kayıt Tekrarı) kayıtlarında "Kilidi Kaldır"a basıldığında ilk okutma zamanını, ilk okutan kullanıcıyı ve barkodu gösteren bir onay penceresi açılır; yönetici onayladıktan sonra `remote_unlock` çalışır.
- **Canlılık ve Temizlik:** 5 sn aralıkla aktif/geçmiş veriyi yeniler + `qr_lock_updated` WebSocket eventiyle anında tazeler; `onUnmounted` içinde interval ve realtime listener temizlenir.
- **Workspace (`qr_scanner.json`):** "Kısa Yollar" kartına `QR Scan Lock Log` (DocType) bağlantısı eklenir.

---

## 6. Builder'a Bırakılanlar (What's Left to the Builder)

- Mevcut bileşenlerin CSS tasarım diliyle (renkler, mobil `@media (max-width: 420px)` kırılımları) uyumlu detay stiller ve sekme/onay penceresi arayüzü.
- TypeScript tip arayüzlerinin güncellenmesi ve kullanılmayan eski `public/qr_scanner/api.ts`, `public/qr_scanner/types.ts` dosyalarının ya güncel API'ye bağlanması ya da temizlenmesi.
- `tests/test_api.py` testlerinin yeni modele göre yenilenmesi (geçerli tarama, yetkisiz rol reddi, `Consecutive` vs `Historical` sınıflandırması, `lock_on_duplicate=0` davranışı, `UniqueValidationError` race condition kilidi, `get_lock_status`, `get_locked_users`, `get_lock_history`, `remote_unlock` ve `verify_unlock_password` metodunun kaldırılmış olması, migration patch testi).
