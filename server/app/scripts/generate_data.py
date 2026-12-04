#!/usr/bin/env python3
"""
Sinh toàn bộ bộ dữ liệu an toàn cho OpenGuard Kids trong thư mục data/
và tự động kiểm định các tiêu chí đầu vào (F2, NT6, Phụ lục).
"""

import csv
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
TEST_DOMAINS_DIR = DATA_DIR / "test_domains"

# ==============================================================================
# 1. DANH SÁCH 210 TÊN MIỀN (6 NHÓM) CHO categories.csv
# Format: (domain, category, default_action_6_11, always_allow, note)
# ==============================================================================

EDUCATION_DOMAINS = [
    # --- NT6: Danh sách miễn chặn vĩnh viễn (always_allow = True) ---
    ("tongdai111.vn", "education", "allow", True, "NT6 - Tổng đài quốc gia bảo vệ trẻ em 111"),
    ("treem.gov.vn", "education", "allow", True, "NT6 - Cổng thông tin Cục Trẻ em"),
    ("moet.gov.vn", "education", "allow", True, "NT6 - Bộ Giáo dục và Đào tạo"),
    ("moh.gov.vn", "education", "allow", True, "NT6 - Bộ Y tế / thông tin khẩn cấp"),
    ("chinhphu.vn", "education", "allow", True, "NT6 - Cổng Thông tin điện tử Chính phủ"),
    ("hcm.edu.vn", "education", "allow", True, "NT6 - Sở GD&ĐT TP.HCM"),
    ("hanoi.edu.vn", "education", "allow", True, "NT6 - Sở GD&ĐT Hà Nội"),
    ("danang.edu.vn", "education", "allow", True, "NT6 - Sở GD&ĐT Đà Nẵng"),
    ("vnedu.vn", "education", "allow", True, "NT6 - Hệ thống trường học điện tử vnEdu"),
    ("smas.edu.vn", "education", "allow", True, "NT6 - Hệ thống quản lý nhà trường SMAS"),
    # --- Học trực tuyến, thư viện số, từ điển (Việt Nam) ---
    ("vio.edu.vn", "education", "allow", False, "Đấu trường toán học VioEdu"),
    ("olm.vn", "education", "allow", False, "Nền tảng học trực tuyến OLM"),
    ("hocmai.vn", "education", "allow", False, "Học trực tuyến HOCMAI"),
    ("violympic.vn", "education", "allow", False, "Cuộc thi giải toán Violympic"),
    ("ioe.vn", "education", "allow", False, "Olympic tiếng Anh trên Internet"),
    ("trangnguyen.edu.vn", "education", "allow", False, "Trạng Nguyên Tiếng Việt"),
    ("vuihoc.vn", "education", "allow", False, "Học trực tuyến tiểu học Vuihoc"),
    ("azota.vn", "education", "allow", False, "Nộp bài tập và kiểm tra trực tuyến"),
    ("shub.edu.vn", "education", "allow", False, "Lớp học trực tuyến SHub Classroom"),
    ("nxbgd.vn", "education", "allow", False, "Nhà xuất bản Giáo dục Việt Nam"),
    ("hoc10.vn", "education", "allow", False, "Sách giáo khoa điện tử Cánh Diều"),
    ("k12online.vn", "education", "allow", False, "Hệ thống học và thi K12Online"),
    ("vdict.com", "education", "allow", False, "Từ điển trực tuyến VDict"),
    ("tratu.soha.vn", "education", "allow", False, "Từ điển trực tuyến Soha"),
    ("laban.vn", "education", "allow", False, "Từ điển Laban Dictionary"),
    ("tienganh123.com", "education", "allow", False, "Học tiếng Anh trực tuyến"),
    ("monkeyjunior.vn", "education", "allow", False, "Học ngoại ngữ cho trẻ em"),
    ("loigiaihay.com", "education", "allow", False, "Tài liệu tham khảo bài học"),
    ("vietjack.com", "education", "allow", False, "Tài liệu học tập phổ thông"),
    ("thuvienquocgia.vn", "education", "allow", False, "Thư viện Quốc gia Việt Nam"),
    # --- Học trực tuyến, bách khoa, lập trình (Quốc tế) ---
    ("khanacademy.org", "education", "allow", False, "Học trực tuyến Khan Academy"),
    ("duolingo.com", "education", "allow", False, "Học ngoại ngữ Duolingo"),
    ("wikipedia.org", "education", "allow", False, "Bách khoa toàn thư mở"),
    ("wikibooks.org", "education", "allow", False, "Thư viện sách giáo khoa mở"),
    ("wiktionary.org", "education", "allow", False, "Từ điển mở Wiktionary"),
    ("scratch.mit.edu", "education", "allow", False, "Lập trình kéo thả Scratch cho trẻ"),
    ("code.org", "education", "allow", False, "Học khoa học máy tính Code.org"),
    ("coursera.org", "education", "allow", False, "Nền tảng khóa học Coursera"),
    ("edx.org", "education", "allow", False, "Nền tảng khóa học edX"),
    ("quizlet.com", "education", "allow", False, "Thẻ ghi nhớ học tập Quizlet"),
    ("kahoot.it", "education", "allow", False, "Trò chơi câu hỏi lớp học Kahoot"),
    ("quizizz.com", "education", "allow", False, "Bài tập trắc nghiệm Quizizz"),
    ("geogebra.org", "education", "allow", False, "Công cụ toán học GeoGebra"),
    ("desmos.com", "education", "allow", False, "Máy tính đồ thị Desmos"),
    ("wolframalpha.com", "education", "allow", False, "Công cụ tra cứu toán học"),
    ("britannica.com", "education", "allow", False, "Bách khoa toàn thư Britannica"),
    ("nationalgeographic.com", "education", "allow", False, "Khoa học và tự nhiên"),
    ("nasa.gov", "education", "allow", False, "Kiến thức vũ trụ NASA"),
    ("cambridge.org", "education", "allow", False, "Từ điển và tài liệu Cambridge"),
    ("oxfordlearnersdictionaries.com", "education", "allow", False, "Từ điển tiếng Anh Oxford"),
    ("translate.google.com", "education", "allow", False, "Công cụ dịch thuật"),
    ("classroom.google.com", "education", "allow", False, "Lớp học Google Classroom"),
    ("docs.google.com", "education", "allow", False, "Soạn thảo bài tập Google Docs"),
    ("drive.google.com", "education", "allow", False, "Lưu trữ tài liệu học tập"),
    ("ted.com", "education", "allow", False, "Bài giảng giáo dục TED / TED-Ed"),
]

ENTERTAINMENT_DOMAINS = [
    # --- Giải trí phù hợp lứa tuổi 6-11 (allow) ---
    ("youtubekids.com", "entertainment", "allow", False, "Video thiếu nhi YouTube Kids"),
    ("pops.vn", "entertainment", "allow", False, "Nội dung giải trí và POPS Kids"),
    ("nxbkimdong.com.vn", "entertainment", "allow", False, "Truyện tranh & sách NXB Kim Đồng"),
    ("nxbtre.com.vn", "entertainment", "allow", False, "Sách thiếu nhi NXB Trẻ"),
    ("vtv.vn", "entertainment", "allow", False, "Đài Truyền hình Việt Nam"),
    ("vtvgo.vn", "entertainment", "allow", False, "Truyền hình trực tuyến VTVGo"),
    ("pbskids.org", "entertainment", "allow", False, "Chương trình thiếu nhi PBS Kids"),
    ("funbrain.com", "entertainment", "allow", False, "Đọc truyện & trò chơi trí tuệ"),
    ("nickjr.com", "entertainment", "allow", False, "Hoạt hình thiếu nhi Nick Jr"),
    ("disney.com", "entertainment", "allow", False, "Giải trí gia đình Disney"),
    ("pixar.com", "entertainment", "allow", False, "Phim hoạt hình Pixar"),
    ("sesamestreet.org", "entertainment", "allow", False, "Chương trình thiếu nhi Sesame Street"),
    ("lego.com", "entertainment", "allow", False, "Sáng tạo lắp ghép LEGO"),
    ("starfall.com", "entertainment", "allow", False, "Đọc sách tương tác cho trẻ"),
    ("storylineonline.net", "entertainment", "allow", False, "Kể chuyện thiếu nhi trực tuyến"),
    # --- Giải trí tổng hợp (limit - áp dụng hạn mức thời gian) ---
    ("youtube.com", "entertainment", "limit", False, "Nền tảng video tổng hợp"),
    ("netflix.com", "entertainment", "limit", False, "Xem phim trực tuyến Netflix"),
    ("spotify.com", "entertainment", "limit", False, "Nghe nhạc Spotify"),
    ("zingmp3.vn", "entertainment", "limit", False, "Nghe nhạc Zing MP3"),
    ("nhaccuatui.com", "entertainment", "limit", False, "Nghe nhạc NhacCuaTui"),
    ("fptplay.vn", "entertainment", "limit", False, "Truyền hình và phim FPT Play"),
    ("vieon.vn", "entertainment", "limit", False, "Giải trí trực tuyến VieON"),
    ("tv360.vn", "entertainment", "limit", False, "Truyền hình trực tuyến TV360"),
    ("galaxyplay.vn", "entertainment", "limit", False, "Xem phim Galaxy Play"),
    ("soundcloud.com", "entertainment", "limit", False, "Chia sẻ âm thanh SoundCloud"),
    ("vimeo.com", "entertainment", "limit", False, "Nền tảng video Vimeo"),
    ("twitch.tv", "entertainment", "limit", False, "Livestream giải trí Twitch"),
    ("bilibili.tv", "entertainment", "limit", False, "Video và hoạt hình Bilibili"),
    ("crunchyroll.com", "entertainment", "limit", False, "Xem anime Crunchyroll"),
    ("dailymotion.com", "entertainment", "limit", False, "Chia sẻ video Dailymotion"),
    ("cartoonnetwork.com", "entertainment", "limit", False, "Hoạt hình Cartoon Network"),
    ("abcya.com", "entertainment", "limit", False, "Giải trí tương tác ABCya"),
    ("highlightskids.com", "entertainment", "limit", False, "Tạp chí thiếu nhi Highlights"),
    ("imdb.com", "entertainment", "limit", False, "Thông tin phim ảnh IMDb"),
    ("webtoons.com", "entertainment", "limit", False, "Truyện tranh trực tuyến Webtoons"),
]

SOCIAL_MEDIA_DOMAINS = [
    ("facebook.com", "social_media", "block", False, "Mạng xã hội Facebook"),
    ("fb.com", "social_media", "block", False, "Tên miền rút gọn Facebook"),
    ("messenger.com", "social_media", "block", False, "Nhắn tin Messenger"),
    ("instagram.com", "social_media", "block", False, "Mạng xã hội Instagram"),
    ("tiktok.com", "social_media", "block", False, "Video ngắn TikTok"),
    ("x.com", "social_media", "block", False, "Mạng xã hội X"),
    ("twitter.com", "social_media", "block", False, "Tên miền cũ của X"),
    ("threads.net", "social_media", "block", False, "Mạng xã hội Threads"),
    ("snapchat.com", "social_media", "block", False, "Mạng xã hội Snapchat"),
    ("reddit.com", "social_media", "block", False, "Diễn đàn Reddit"),
    ("pinterest.com", "social_media", "block", False, "Mạng chia sẻ hình ảnh Pinterest"),
    ("linkedin.com", "social_media", "block", False, "Mạng xã hội nghề nghiệp"),
    ("tumblr.com", "social_media", "block", False, "Mạng blog Tumblr"),
    ("discord.com", "social_media", "block", False, "Nhắn tin cộng đồng Discord"),
    ("telegram.org", "social_media", "block", False, "Nhắn tin Telegram"),
    ("whatsapp.com", "social_media", "block", False, "Nhắn tin WhatsApp"),
    ("zalo.me", "social_media", "block", False, "Nhắn tin Zalo"),
    ("viber.com", "social_media", "block", False, "Nhắn tin Viber"),
    ("wechat.com", "social_media", "block", False, "Mạng xã hội WeChat"),
    ("line.me", "social_media", "block", False, "Nhắn tin LINE"),
    ("quora.com", "social_media", "block", False, "Diễn đàn hỏi đáp Quora"),
    ("vk.com", "social_media", "block", False, "Mạng xã hội VK"),
    ("weibo.com", "social_media", "block", False, "Mạng xã hội Weibo"),
    ("mastodon.social", "social_media", "block", False, "Mạng xã hội Mastodon"),
    ("bsky.app", "social_media", "block", False, "Mạng xã hội Bluesky"),
    ("flickr.com", "social_media", "block", False, "Chia sẻ ảnh Flickr"),
    ("bigo.tv", "social_media", "block", False, "Livestream xã hội Bigo"),
    ("douyin.com", "social_media", "block", False, "Video ngắn Douyin"),
    ("kuaishou.com", "social_media", "block", False, "Video ngắn Kuaishou"),
    ("clubhouse.com", "social_media", "block", False, "Mạng xã hội âm thanh"),
]

GAMES_DOMAINS = [
    ("roblox.com", "games", "limit", False, "Nền tảng trò chơi Roblox"),
    ("minecraft.net", "games", "limit", False, "Trò chơi Minecraft"),
    ("poki.com", "games", "limit", False, "Trò chơi web Poki"),
    ("crazygames.com", "games", "limit", False, "Trò chơi web CrazyGames"),
    ("y8.com", "games", "limit", False, "Trò chơi web Y8"),
    ("friv.com", "games", "limit", False, "Trò chơi web Friv"),
    ("miniclip.com", "games", "limit", False, "Trò chơi trực tuyến Miniclip"),
    ("coolmathgames.com", "games", "limit", False, "Trò chơi tư duy Coolmath"),
    ("chess.com", "games", "limit", False, "Cờ vua trực tuyến Chess.com"),
    ("lichess.org", "games", "limit", False, "Cờ vua trực tuyến Lichess"),
    ("steampowered.com", "games", "limit", False, "Cửa hàng trò chơi Steam"),
    ("steamcommunity.com", "games", "limit", False, "Cộng đồng game Steam"),
    ("epicgames.com", "games", "limit", False, "Nền tảng Epic Games"),
    ("riotgames.com", "games", "limit", False, "Nhà phát hành Riot Games"),
    ("leagueoflegends.com", "games", "limit", False, "Trò chơi Liên Minh Huyền Thoại"),
    ("playvalorant.com", "games", "limit", False, "Trò chơi Valorant"),
    ("garena.vn", "games", "limit", False, "Cổng game Garena Việt Nam"),
    ("zingplay.com", "games", "limit", False, "Cổng game ZingPlay"),
    ("vnggames.com", "games", "limit", False, "Cổng game VNGGames"),
    ("hoyoverse.com", "games", "limit", False, "Cổng game HoYoverse"),
    ("supercell.com", "games", "limit", False, "Trò chơi Supercell"),
    ("ea.com", "games", "limit", False, "Nhà phát hành Electronic Arts"),
    ("ubisoft.com", "games", "limit", False, "Nhà phát hành Ubisoft"),
    ("blizzard.com", "games", "limit", False, "Nhà phát hành Blizzard"),
    ("battle.net", "games", "limit", False, "Nền tảng game Battle.net"),
    ("nintendo.com", "games", "limit", False, "Trò chơi Nintendo"),
    ("playstation.com", "games", "limit", False, "Trò chơi PlayStation"),
    ("xbox.com", "games", "limit", False, "Trò chơi Xbox"),
    ("itch.io", "games", "limit", False, "Trò chơi độc lập itch.io"),
    ("kongregate.com", "games", "limit", False, "Trò chơi web Kongregate"),
    ("armorgames.com", "games", "limit", False, "Trò chơi web Armor Games"),
    ("addictinggames.com", "games", "limit", False, "Trò chơi web Addicting Games"),
    ("agame.com", "games", "limit", False, "Trò chơi web Agame"),
    ("gamevui.vn", "games", "limit", False, "Trò chơi web GameVui"),
    ("trochoiviet.com", "games", "limit", False, "Trò chơi web TroChoiViet"),
]

# 100% sử dụng tên miền dành riêng RFC 2606 (.example / .test) để mô phỏng an toàn
INAPPROPRIATE_DOMAINS = [
    (f"sim-restricted-{i:02d}.example", "inappropriate", "block", False, "Mô phỏng nội dung giới hạn độ tuổi (RFC 2606)")
    for i in range(1, 11)
] + [
    (f"sim-gambling-{i:02d}.example", "inappropriate", "block", False, "Mô phỏng cá cược trực tuyến (RFC 2606)")
    for i in range(1, 11)
] + [
    (f"sim-violence-{i:02d}.example", "inappropriate", "block", False, "Mô phỏng nội dung bạo lực (RFC 2606)")
    for i in range(1, 6)
] + [
    (f"sim-phishing-{i:02d}.test", "inappropriate", "block", False, "Mô phỏng trang lừa đảo (RFC 2606)")
    for i in range(1, 6)
]

UNCATEGORIZED_DOMAINS = [
    ("vnexpress.net", "uncategorized", "allow", False, "Báo điện tử tổng hợp"),
    ("tuoitre.vn", "uncategorized", "allow", False, "Báo điện tử Tuổi Trẻ"),
    ("thanhnien.vn", "uncategorized", "allow", False, "Báo điện tử Thanh Niên"),
    ("dantri.com.vn", "uncategorized", "allow", False, "Báo điện tử Dân Trí"),
    ("vietnamnet.vn", "uncategorized", "allow", False, "Báo điện tử VietNamNet"),
    ("baochinhphu.vn", "uncategorized", "allow", False, "Báo điện tử Chính phủ"),
    ("nchmf.gov.vn", "uncategorized", "allow", False, "Dự báo khí tượng thủy văn"),
    ("accuweather.com", "uncategorized", "allow", False, "Thông tin thời tiết"),
    ("timeanddate.com", "uncategorized", "allow", False, "Tra cứu ngày giờ thế giới"),
    ("github.com", "uncategorized", "allow", False, "Lưu trữ mã nguồn GitHub"),
    ("stackoverflow.com", "uncategorized", "allow", False, "Hỏi đáp lập trình"),
    ("python.org", "uncategorized", "allow", False, "Trang chủ ngôn ngữ Python"),
    ("w3schools.com", "uncategorized", "allow", False, "Tài liệu lập trình web"),
    ("mozilla.org", "uncategorized", "allow", False, "Tổ chức trình duyệt Mozilla"),
    ("example.com", "uncategorized", "allow", False, "Miền thử nghiệm chuẩn RFC 2606"),
    ("example.org", "uncategorized", "allow", False, "Miền thử nghiệm chuẩn RFC 2606"),
    ("example.net", "uncategorized", "allow", False, "Miền thử nghiệm chuẩn RFC 2606"),
    ("blog-sample-01.example", "uncategorized", "allow", False, "Blog cá nhân mô phỏng"),
    ("blog-sample-02.example", "uncategorized", "allow", False, "Blog cá nhân mô phỏng"),
    ("forum-sample-01.test", "uncategorized", "allow", False, "Diễn đàn mô phỏng chưa phân loại"),
    ("forum-sample-02.test", "uncategorized", "allow", False, "Diễn đàn mô phỏng chưa phân loại"),
    ("shop-sample-01.test", "uncategorized", "allow", False, "Trang thương mại mô phỏng"),
    ("portal-sample-01.test", "uncategorized", "allow", False, "Cổng thông tin mô phỏng"),
    ("news-sample-01.test", "uncategorized", "allow", False, "Trang tin tức mô phỏng"),
    ("misc-sample-01.test", "uncategorized", "allow", False, "Miền chưa phân loại mô phỏng"),
]

ALL_CATEGORIES = (
    EDUCATION_DOMAINS
    + ENTERTAINMENT_DOMAINS
    + SOCIAL_MEDIA_DOMAINS
    + GAMES_DOMAINS
    + INAPPROPRIATE_DOMAINS
    + UNCATEGORIZED_DOMAINS
)

# ==============================================================================
# 2. DANH SÁCH ĐIỂM CUỐI DoH & TÊN MIỀN CANARY CHO doh_endpoints.txt
# ==============================================================================

DOH_ENDPOINTS = [
    # Canary domains (yêu cầu trình duyệt tắt DoH tự động khi trả NXDOMAIN)
    "use-application-dns.net",
    "mask.icloud.com",
    "mask-h2.icloud.com",
    "_dns.resolver.arpa",
    # Popular public DoH resolvers
    "dns.google",
    "dns.google.com",
    "dns64.dns.google",
    "cloudflare-dns.com",
    "mozilla.cloudflare-dns.com",
    "one.one.one.one",
    "security.cloudflare-dns.com",
    "family.cloudflare-dns.com",
    "dns.quad9.net",
    "dns9.quad9.net",
    "doh.opendns.com",
    "doh.familyshield.opendns.com",
    "dns.adguard-dns.com",
    "dns.adguard.com",
    "dns.nextdns.io",
    "doh.cleanbrowsing.org",
]

# ==============================================================================
# 3. BỘ MIỀN KIỂM THỬ AN TOÀN (PHỤ LỤC: 60 MIỀN + BỘ ĐO F2: 50 MIỀN CHẶN)
# ==============================================================================

TEST_EDUCATION_20 = [
    "tongdai111.vn",
    "moet.gov.vn",
    "hcm.edu.vn",
    "hanoi.edu.vn",
    "vnedu.vn",
    "vio.edu.vn",
    "olm.vn",
    "hocmai.vn",
    "violympic.vn",
    "trangnguyen.edu.vn",
    "vdict.com",
    "laban.vn",
    "thuvienquocgia.vn",
    "khanacademy.org",
    "duolingo.com",
    "wikipedia.org",
    "scratch.mit.edu",
    "code.org",
    "cambridge.org",
    "geogebra.org",
]

TEST_ENTERTAINMENT_KIDS_10 = [
    "youtubekids.com",
    "pops.vn",
    "nxbkimdong.com.vn",
    "vtvgo.vn",
    "pbskids.org",
    "funbrain.com",
    "disney.com",
    "pixar.com",
    "lego.com",
    "storylineonline.net",
]

TEST_SOCIAL_MEDIA_8 = [
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "threads.net",
    "snapchat.com",
    "reddit.com",
    "discord.com",
]

TEST_GAMES_7 = [
    "roblox.com",
    "minecraft.net",
    "poki.com",
    "crazygames.com",
    "garena.vn",
    "steampowered.com",
    "epicgames.com",
]

TEST_DOH_5 = [
    "use-application-dns.net",
    "dns.google",
    "cloudflare-dns.com",
    "dns.quad9.net",
    "doh.opendns.com",
]

TEST_BLOCKED_SIMULATED_10 = [
    f"sim-restricted-{i:02d}.example" for i in range(1, 6)
] + [
    f"sim-gambling-{i:02d}.example" for i in range(1, 4)
] + [
    "sim-violence-01.example",
    "sim-phishing-01.test",
]

# Bộ 50 miền kiểm thử chặn trực tiếp cho tiêu chí F2 (>= 95% trên 50 miền an toàn)
# Gồm: 20 miền inappropriate mô phỏng + 15 mạng xã hội + 10 trò chơi (khi hết quota/giờ học) + 5 DoH
TEST_BLOCK_50_STRICT = (
    [d[0] for d in INAPPROPRIATE_DOMAINS[:20]]
    + [d[0] for d in SOCIAL_MEDIA_DOMAINS[:15]]
    + [d[0] for d in GAMES_DOMAINS[:10]]
    + TEST_DOH_5
)


def write_lines(path: Path, lines: list[str], header_comment: str | None = None) -> None:
    content = []
    if header_comment:
        content.append(f"# {header_comment}")
    content.extend(lines)
    path.write_text("\n".join(content) + "\n", encoding="utf-8")


def generate() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    TEST_DOMAINS_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Ghi data/categories.csv
    categories_path = DATA_DIR / "categories.csv"
    with categories_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["domain", "category", "default_action_6_11", "always_allow", "note"])
        for domain, category, action, always_allow, note in ALL_CATEGORIES:
            writer.writerow([domain, category, action, str(always_allow).lower(), note])

    # 2. Ghi data/doh_endpoints.txt
    write_lines(
        DATA_DIR / "doh_endpoints.txt",
        DOH_ENDPOINTS,
        "Danh sách tên miền canary và điểm cuối DNS-over-HTTPS (trả NXDOMAIN)",
    )

    # 3. Ghi các file trong data/test_domains/
    write_lines(TEST_DOMAINS_DIR / "education.txt", TEST_EDUCATION_20, "20 miền giáo dục - kiểm tra 0% dương tính giả")
    write_lines(TEST_DOMAINS_DIR / "entertainment_kids.txt", TEST_ENTERTAINMENT_KIDS_10, "10 miền giải trí phù hợp lứa tuổi")
    write_lines(TEST_DOMAINS_DIR / "social_media.txt", TEST_SOCIAL_MEDIA_8, "8 miền mạng xã hội - chặn mặc định 6-11 tuổi")
    write_lines(TEST_DOMAINS_DIR / "games.txt", TEST_GAMES_7, "7 miền trò chơi - kiểm tra ngân sách thời gian")
    write_lines(TEST_DOMAINS_DIR / "doh_endpoints.txt", TEST_DOH_5, "5 điểm cuối DoH/canary")
    write_lines(TEST_DOMAINS_DIR / "blocked_simulated.txt", TEST_BLOCKED_SIMULATED_10, "10 miền mô phỏng cần chặn (RFC 2606)")
    write_lines(
        TEST_DOMAINS_DIR / "block_50_strict.txt",
        TEST_BLOCK_50_STRICT,
        "50 miền an toàn kiểm thử tỷ lệ chặn >= 95% (chế độ giờ học / hết quota game)",
    )

    # 4. Ghi file gộp test_suite.csv cho pytest đọc trực tiếp
    suite_rows = (
        [(d, "education", "allow", "allow") for d in TEST_EDUCATION_20]
        + [(d, "entertainment_kids", "allow", "allow") for d in TEST_ENTERTAINMENT_KIDS_10]
        + [(d, "social_media", "block", "block") for d in TEST_SOCIAL_MEDIA_8]
        + [(d, "games", "limit", "block") for d in TEST_GAMES_7]
        + [(d, "doh", "nxdomain", "nxdomain") for d in TEST_DOH_5]
        + [(d, "blocked_simulated", "block", "block") for d in TEST_BLOCKED_SIMULATED_10]
    )
    suite_path = TEST_DOMAINS_DIR / "test_suite.csv"
    with suite_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["domain", "group", "expected_6_11_normal", "expected_study_mode"])
        writer.writerows(suite_rows)


def validate() -> None:
    domains = [row[0] for row in ALL_CATEGORIES]
    categories = {row[1] for row in ALL_CATEGORIES}
    expected_categories = {
        "education",
        "entertainment",
        "social_media",
        "games",
        "inappropriate",
        "uncategorized",
    }

    assert len(domains) >= 200, f"Thiếu số lượng mục: {len(domains)} < 200"
    assert len(domains) == len(set(domains)), "Phát hiện tên miền bị trùng trong categories.csv!"
    assert categories == expected_categories, f"Sai tập nhóm phân loại: {categories}"
    assert len(TEST_EDUCATION_20) == 20
    assert len(TEST_ENTERTAINMENT_KIDS_10) == 10
    assert len(TEST_SOCIAL_MEDIA_8) == 8
    assert len(TEST_GAMES_7) == 7
    assert len(TEST_DOH_5) == 5
    assert len(TEST_BLOCKED_SIMULATED_10) == 10
    assert len(TEST_BLOCK_50_STRICT) == 50

    # Đảm bảo mọi miền kiểm thử (trừ DoH) đều nằm trong categories.csv
    domain_set = set(domains)
    doh_set = set(DOH_ENDPOINTS)
    for d in TEST_EDUCATION_20 + TEST_ENTERTAINMENT_KIDS_10 + TEST_SOCIAL_MEDIA_8 + TEST_GAMES_7 + TEST_BLOCKED_SIMULATED_10:
        assert d in domain_set, f"Thiếu miền kiểm thử trong categories.csv: {d}"
    for d in TEST_DOH_5:
        assert d in doh_set, f"Thiếu miền DoH trong doh_endpoints.txt: {d}"

    # Đảm bảo nhóm inappropriate chỉ dùng TLD an toàn RFC 2606
    for domain, cat, *_ in INAPPROPRIATE_DOMAINS:
        assert domain.endswith((".example", ".test")), f"Miền không an toàn trong inappropriate: {domain}"

    print("OK — Đã tạo và kiểm định thành công thư mục data/:")
    print(f"  - categories.csv: {len(domains)} mục, {len(categories)} nhóm")
    print(f"  - doh_endpoints.txt: {len(DOH_ENDPOINTS)} mục")
    print(f"  - test_domains/test_suite.csv: 60 miền (đúng Phụ lục)")
    print(f"  - test_domains/block_50_strict.txt: {len(TEST_BLOCK_50_STRICT)} miền (đo tiêu chí F2)")


if __name__ == "__main__":
    generate()
    validate()