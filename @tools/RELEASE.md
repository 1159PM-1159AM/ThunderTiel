# ออก release ของ ThunderTiel (Google Drive)

ใช้วิธีเดียวกับ Spider Tools (`Spider-tools/@tools`) ทุกอย่าง ต่างกันแค่ชื่อไฟล์และเลขเวอร์ชัน

## ระบบทำงานยังไง

- โฟลเดอร์ Drive: https://drive.google.com/drive/folders/137bTzq-XxafA6-EEWFWcLlErdd6NpLxO
- ในโฟลเดอร์มี `versions.json` 1 ไฟล์ (file ID ต้องไม่เปลี่ยน) กับ zip ของแต่ละเวอร์ชัน
- `versions.json` เป็น list เรียงใหม่สุดก่อน แบบเดียวกับ Spider Tools:

  ```json
  [
    {"filename": "ThunderTiel_v1.0.3", "file_id": "<file ID ของ zip>", "version": "1.0.3"}
  ]
  ```

- zip ชื่อ `ThunderTiel_v<เวอร์ชัน>.zip` ข้างในมีโฟลเดอร์ `ThunderTiel/` โฟลเดอร์เดียว (มี `__init__.py` อยู่ในนั้น)
  แบบเดียวกับที่ติดตั้งผ่าน Blender > Install from Disk ได้
- add-on อ่าน `versions.json` จาก `JSON_FILE_ID` ใน `ThunderTiel/updater.py` ถ้ามีเวอร์ชันใหม่กว่า bl_info
  ไอคอนอัปเดตใน Top Bar จะเป็นสีแดง กด Update แล้วจะโหลด zip จาก Drive มาติดตั้งทับ (Restart Blender)

## ตั้งค่าครั้งแรก

1. อัปโหลด `versions.json` ที่มีแค่ `[]` เข้าโฟลเดอร์ Drive ด้านบน
2. แชร์ไฟล์ (หรือทั้งโฟลเดอร์) เป็น **Anyone with the link** (Viewer)
3. คลิกขวา `versions.json` > Share > Copy link แล้ววางใน `JSON_FILE_ID = "..."` ใน `ThunderTiel/updater.py`
4. ห้ามลบแล้วอัปโหลด `versions.json` ใหม่ ถ้าจะแทนให้ใช้ Manage versions > Upload new version (file ID เดิม)

## ออก release

ดับเบิลคลิก `Update Release.exe` (สร้างด้วย `build_update_release_exe.bat`) หรือ `release.bat`

1. เลขเวอร์ชันตั้งให้อัตโนมัติ = เลขท้าย +1 (เช่น 1.0.2 -> 1.0.3) แก้เองได้
2. **สร้าง zip**: แก้ bl_info version, สร้าง `ThunderTiel_v<ver>.zip` และตรวจ zip ด้วยฟังก์ชันเดียวกับ updater
3. อัปโหลด zip เข้าโฟลเดอร์ Drive แล้ววางลิงก์ (หรือตั้ง "อัปโหลดตรง" ผ่าน Apps Script ครั้งเดียว
   ต้องใช้บัญชี Google ที่เป็นเจ้าของโฟลเดอร์)
4. **เผยแพร่**: เพิ่มเวอร์ชันใหม่ไว้บนสุดของ `versions.json` แล้วตรวจว่า updater เห็นแล้ว

ไฟล์ทำงาน (zip, backup ของ versions.json, ค่าที่ตั้งไว้) อยู่ที่ `Documents\ThunderTiel releases\` ไม่อยู่ใน repo

คำสั่งแบบ command line:

```
release.bat                  ถามทีละขั้น
release.bat --build-only     สร้าง zip อย่างเดียว (ใช้ได้แม้ยังไม่ใส่ JSON_FILE_ID)
release.bat --publish-only   zip อัปโหลดแล้ว เพิ่มเข้า versions.json อย่างเดียว
release.bat --version 1.1.0  ตั้งเลขเวอร์ชันเอง
```
