# spritual-reflections-blog-backup

[alex-kwok.blogspot.com](https://alex-kwok.blogspot.com) 嘅完整備份：全部文章嘅內文、metadata、嵌入連結同圖片。每個星期日香港時間 20:30 自動更新。

## 下載備份

去 **[Releases → blog-backup](../../releases/tag/blog-backup)**：

| 檔案 | 內容 |
|---|---|
| `articles-<年份>.zip` | 該年每篇文章一個資料夾（見下面） |
| `posts.csv` | 全部文章索引，每篇一行 |
| `images.csv` | 每張圖片一行 |
| `embeds.csv` | 每個嵌入連結（YouTube、Blogger 影片等）一行 |

三個 CSV 亦放咗喺呢個 repo 入面，可以直接喺 GitHub 睇：[posts.csv](posts.csv)、[images.csv](images.csv)、[embeds.csv](embeds.csv)。用 Excel 開，中文唔會亂碼。

## CSV 欄位

| 檔案 | 欄位 |
|---|---|
| `posts.csv` | 編號、日期、時間、標題、標籤、圖片數、嵌入數、留言數、地點、網址 |
| `images.csv` | 編號、日期、標題、圖片序號、圖片地址、備份檔案、網址 |
| `embeds.csv` | 編號、日期、標題、嵌入地址、網址 |

「編號」對應返同一篇文章，由最舊（1）排到最新。「圖片地址」係原尺寸圖片嘅網址，「備份檔案」係圖片喺 zip 入面嘅位置。

## 每篇文章資料夾

解壓 zip 之後，每篇文章係 `articles/<發佈日期>_<網址名稱>/`：

| 檔案 | 內容 |
|---|---|
| `post.html` | 用瀏覽器打開就可以離線睇，圖片用本地檔案 |
| `content.txt` | 純文字內文 |
| `content.html` | Blogger 原本嘅內文 HTML |
| `metadata.json` | 標題、日期、網址、標籤、圖片同嵌入連結清單、所有外連連結 |
| `images/` | 文章入面所有圖片（原尺寸） |

有少數圖片已經喺原本網站消失，下載唔到；佢哋嘅地址同錯誤記錄喺該篇嘅 `metadata.json`（`error` 欄），每次更新都會再試。

## 點樣運作

`backup_blog.py` 讀網誌公開嘅 feed（唔使 API key，只用 Python 標準庫），寫出 CSV 同每篇文章資料夾。內容冇改過嘅文章唔會重新下載。`.github/workflows/backup.yml` 每星期跑一次，亦可以喺 Actions → blog-backup → Run workflow 手動跑。

```sh
python3 backup_blog.py --out backup              # 完整備份
python3 backup_blog.py --out backup --csv-only   # 只出 CSV
python3 -m unittest discover -s tests            # 測試
```
