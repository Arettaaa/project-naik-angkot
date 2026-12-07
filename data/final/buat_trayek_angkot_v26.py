# buat rute trayek dari data sk plus (pyqgis), jalankan dari python console qgis
# sk plus = 60 rute sk (trayek 01-30) + perbaikan t30 (perbaiki_rute_sk.py) + 4 trayek lama (tambah_trayek_lama.py)
# script ini cuma bagian daftar jalan sk -> rute, dua tambahan lain dikerjakan script terpisah
# v27 = revisi dari v26: biaya dijkstra dikali bobot jalan (sk 1x, lain 4x, gang 16x), data final awal dari v26 tanpa bobot
import os, re, json, time, csv, difflib, urllib.request, urllib.parse
from collections import defaultdict
from qgis.core import *
from qgis.PyQt.QtCore import QVariant
import processing

# folder kerja, semua file hasil dan cache disimpan di sini
HOME         = r"D:\Kuliah\Semester 5\GIS\data"
os.makedirs(HOME, exist_ok=True)
ROADS_PATH   = os.path.join(HOME, "osm_jalan_bogor.geojson")
# nama file hasil dikasih nomor versi (v2, v3, ...) biar file lama ga ketimpa
def next_output_path(stem, ext):
    candidate = os.path.join(HOME, f"{stem}_FINAL{ext}")
    i = 2
    while os.path.exists(candidate):
        candidate = os.path.join(HOME, f"{stem}_FINAL_v{i}{ext}")
        i += 1
    return candidate

OUT_PATH      = next_output_path("trayek_angkot_snapped", ".geojson")
LAPORAN_PATH  = next_output_path("laporan_trayek", ".csv")
NAMA_OSM_PATH = next_output_path("nama_osm_trayek", ".csv")
PLACE_CACHE   = os.path.join(HOME, "place_cache_bogor.json")
# kotak area unduhan osm (kota bogor + ciawi, dramaga, ciparigi)
BBOX_SWNE    = (-6.72, 106.70, -6.50, 106.90)
USE_ONEWAY   = True
# batas jarak (meter) buat nyambungin tempat, jalan, dan simpang
MAX_LINK_M   = 600
MAX_BRIDGE   = 3000
MAX_RETIE_M  = 150
JUNCTION_TOL = 30
# jalur satu arah dianggap muter kejauhan kalau > 3x jalur dua arah dan selisihnya > 1500 m
DETOUR_RATIO = 3
DETOUR_MIN_M = 1500
MAX_NAMES    = 12
# bobot biaya jalan: ada di daftar sk 1x, jalan lain 4x, gang 16x
BOBOT_SK, BOBOT_LAIN, BOBOT_GANG = 1, 4, 16
# overpass buat jalan, nominatim buat nama tempat
OVERPASS     = ["https://overpass-api.de/api/interpreter",
                "https://overpass.kumi.systems/api/interpreter"]
NOMINATIM    = "https://nominatim.openstreetmap.org/search"
# jenis jalan osm yang dipakai
HIGHWAY      = ("motorway|trunk|primary|secondary|tertiary|unclassified|residential|"
                "living_street|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link")
# utm 48s (meter) buat hitung jarak, wgs84 buat simpan
WORK_CRS     = QgsCoordinateReferenceSystem("EPSG:32748")
WGS84        = QgsCoordinateReferenceSystem("EPSG:4326")

# titik manual (lat, lon), selalu dipakai duluan dibanding pencarian nama
MANUAL_POINTS = {
    "Terminal Laladon":       (-6.57653945, 106.75294598),
    "Terminal Ciparigi":      (-6.54244060, 106.81565051),
    "Terminal Baranangsiang": (-6.60408599, 106.80595849),
    "Terminal Merdeka":       (-6.59237627, 106.78641837),
    "Belanova":               (-6.56588,    106.84483),
    "Terminal Bubulak": (-6.569292, 106.755167),
    "Terminal Ciawi":   (-6.653394649350661, 106.84568348835717),
    "Stasiun Bogor":    (-6.594289, 106.790770),
    "Bogor Trade Mall": (-6.605046, 106.796286),
    "Pasar Anyar":      (-6.592200, 106.792550),
    "Ciparigi":         (-6.542291, 106.815599),
    "Bina Marga":       (-6.600470, 106.824367),
    "Pondok Rumput":    (-6.570926, 106.793735),
    "Cimahpar":         (-6.587324, 106.832435),
    "Cipinang Gading":  (-6.626694, 106.803290),
    "Perum Yasmin":     (-6.565362, 106.775353),
    "Kencana":          (-6.528220, 106.786421),
    "Jl. Buntar":       (-6.640158, 106.823561),
    "Pabuaran":         (-6.63443,  106.804883),
    "Salabenda":            (-6.5349368700791945, 106.76100066788919),
    "Perum Bogor Country":  (-6.551398868474265,  106.77479223451004),
    "Pasar Padasuka":       (-6.6083380809055265, 106.80194110925822),
    "Warung Jambu":         (-6.569187218589615,  106.80812018098295),
    "Warung Jambu Timur":   (-6.568693, 106.808524),
    "Yasmin":           (-6.565100, 106.775000),
    # yang provisional belum diverifikasi di peta, cek tanda JAUH di console
    "Pomad":           (-6.5480, 106.8235),
    "Simpang Pomad":   (-6.5480, 106.8235),
    "Cideres":         (-6.55319, 106.76544),
    "Jl. Roda":        (-6.6053, 106.8016),
    "Jl. R. Kan An":   (-6.5742, 106.8197),
    
}

# alias ejaan nama jalan di pdf vs di osm
STREET_ALIAS = {
    "otista": ["otto iskandardinata", "otto iskandar dinata"],
    "otto iskandardinata": ["otista", "otto iskandar dinata"],
    "cimanggu ry": ["cimanggu"],
    "pandu": ["kh achmad adnawijaya"],
    "ahmad yani": ["jenderal ahmad yani", "jenderal a yani"],
    "jenderal a yani": ["jenderal ahmad yani", "ahmad yani", "a yani"],
    "sudirman": ["jenderal sudirman"],
    "a sobana": ["h achmad sobana", "ahmad sobana", "achmad sobana"],
    "h ahmad sobana": ["h achmad sobana", "ahmad sobana", "achmad sobana"],
    "dr saptaji hadiprawira": ["brigjen saptaji hadiprawira", "brigadir jenderal saptaji hadiprawira"],
    "brigjen saptaji hadiprawira": ["brigadir jenderal saptaji hadiprawira"],
    "bogor nirwana residence": ["bogor nirwana residen", "bnr"],
    "kh abdullah bin nuh": ["kyai haji raden abdullah bin nuh"],
    "ibrahim adji": ["letjen ibrahim adjie"],
    "syarief bustaman": ["r saleh s bustaman", "r syarief bustaman"],
    "r syarief bustaman": ["r saleh s bustaman"],
    "simp bantar kemang": ["bantar kemang"],
    "perum yasmin": ["yasmin raya"],
    "sadane": ["sedane"],
    "rd hanafiah": ["raden khanafiah"],
    "dr sumeru": ["dr semeru", "dokter semeru"],
    "dr semeru": ["dr sumeru", "dokter semeru"],
    "ir h djuanda": ["ir juanda", "ir h juanda", "ir h djuanda"],
    "jl ir h djuanda": ["ir juanda", "ir h juanda", "ir h djuanda"],
    "ir h juanda": ["insinyur haji juanda", "juanda"],
    "soleh iskandar": ["kh soleh iskandar", "kh sholeh iskandar", "sholeh iskandar"],
    "kh soleh iskandar": ["soleh iskandar", "kh sholeh iskandar", "sholeh iskandar"],
    "kh sholeh iskandar": ["kh soleh iskandar", "soleh iskandar", "sholeh iskandar"],
    "sancang": ["jalan sancang"],
    "raya pajajaran": ["pajajaran"],
    "pajajaran": ["padjadjaran", "padjajaran", "raya padjadjaran"],
    "soemantadiredja": ["soemantri diredja", "soemantadiredja", "sumantri diredja"],
    "warung legok": ["simpang warung legok", "warung-legok"],
    "simp warung legok": ["warung legok", "simpang warung legok"],
    "curug indah": ["jalan curug indah"],
    "sindang barang pilar i": ["sindang barang pilar 1", "sindang barang pilar satu"],
    "rd koyong": ["raden koyong", "r d koyong"],
    "simpang talang": ["simp talang"],
    "cideres": ["cideras"],
    "perum bogor country": ["bogor country", "perumahan bogor country"],
    "bojong neros": ["bojongneros"],
    "kedung halang": ["kd halang", "raya pemda kd halang"],
    "pakuan": ["jalan pakuan"],
    "tol jagorawi": ["tol jakarta bogor ciawi", "tol bogor ciawi sukabumi"],
    "perum villa bogor indah": ["villa bogor indah", "bogor indah"],
    "kh achmad syams": ["kol h achmad syam", "kol h achmad syams", "achmad syam", "achmad syams"],
    "terusan katulampa": ["katulampa"],
}

# alias tambahan, digabung ke STREET_ALIAS di bawah
_TAMBAHAN = {
    "tajur": ["bogor sukabumi", "sukabumi"],
    "batutulis": ["batu tulis"],
    "lawang gintung": ["lawanggintung"],
    "brigjen saptaji hadiprawira": ["brigjen saptaji hadi prawira", "saptaji hadi prawira"],
    "dr saptaji hadiprawira": ["brigjen saptaji hadi prawira", "saptaji hadi prawira"],
    "kol h achmad syam": ["kol haji achmad syam", "kolonel haji achmad syam"],
    "kh achmad syams": ["kol haji achmad syam", "kolonel haji achmad syam"],
    "pemda kd halang": ["kedung halang"],
    "sindang barang": ["sindangbarang", "sindangbarang jero"],
}
for _k, _v in _TAMBAHAN.items():
    STREET_ALIAS[_k] = list(dict.fromkeys(STREET_ALIAS.get(_k, []) + _v))

# koreksi alias biar ga nyasar ke jalan lain (gang pandu, kayu manis)
STREET_ALIAS["kh achmad adnawijaya"] = ["ahmad adnawijaya", "achmad adnawijaya", "kh ahmad adnawijaya"]
STREET_ALIAS["curug"] = ["curug mekar"]
STREET_ALIAS["sindang barang"] = STREET_ALIAS.get("sindang barang", []) + ["kh tubagus muhammad falak"]
STREET_ALIAS["kayumanis"] = []
STREET_ALIAS["ciremai"] = ["ceremai"]
STREET_ALIAS["ciremai ujung"] = ["ceremai ujung", "ceremai"]
# yasmin raya ga nyambung ke saptaji, wijaya kusuma raya yang nyambung
STREET_ALIAS["yasmin"] = ["wijaya kusuma"]
# nama yang harus persis sama (jl curug jangan ke curug nangka)
EXACT_ONLY = {"curug"}

# nama osm yang terlalu umum, jangan dipakai buat mencocokkan
GENERIC_NAMES = {"bogor"}
# awalan nama yang dianggap tempat, bukan jalan
PLACE_PREFIX = ("terminal", "pasar", "taman", "universitas", "perum", "villa", "simp",
                "bogor trade", "warung", "jembatan", "air mancur", "gunung", "sbj", "barat kota",
                "stasiun", "vila", "mutiara bogor", "baranangsiang")

# simpang yang ga ada di osm, dilewati (posisinya ketahuan dari jalan kiri-kanannya)
IGNORE_TOKENS = {"Simpang Mawar", "Simpang Talang", "Simpang Marwan", "Simpang Curug", "Simpang Curug Mekar",
                 "Simpang SDN Kukupu", "Simp. Warung Legok", "Warung Legok",
                 "Jl. Mall 1", "Detour Road", "Jl. Curug Indah", "Jl. Sindang Barang Pilar I",
                 "Jl. Soemantadiredja", "Jl. Rd. Koyong", "Jl. Rawajaha", "Jl. Mekarwangi", "Jl. Mekar Wangi",
                 "Jl. Rambutan", "Jl. R.1", "Pabuaran Poncol", "Jl. Sukasari III", "Jl. Johar",
                 "Setu Asem", "Jl. Setu Asem"}
LAST_INFO = []

# aturan khusus bogor trade mall (buang jangkar jalan sebelumnya)
NO_STREET_ANCHOR = {"Bogor Trade Mall": {"Jl. Ir.H. Djuanda", "Jl. Otista"}}
DROP_JUNCTION_BEFORE = {"Bogor Trade Mall"}

# daftar jalan per trayek dari sk pemkot bogor 14 maret 2017 (ejaan dirapikan, u turn dan transfer point dibuang)
# format: kode|nama|arah|jalur|sumber, kolom sumber ditulis apa adanya
# tpk-4 berangkat di pdf mulai dari ciparigi, ditulis apa adanya
DATA = """
TPK-1|Terminal Bubulak – Terminal Baranangsiang|Berangkat|Terminal Bubulak > Jl. KH. Abdullah Bin Nuh > Jl. KH. Sholeh Iskandar > Jl. Raya Pajajaran > Terminal Baranangsiang|PDF Dishub 2025
TPK-1|Terminal Bubulak – Terminal Baranangsiang|Pulang|Terminal Baranangsiang > Jl. Raya Pajajaran > Jl. KH. Sholeh Iskandar > Jl. KH. Abdullah Bin Nuh > Terminal Bubulak|PDF Dishub 2025
TPK-2|Terminal Ciawi – Terminal Bubulak via Baranangsiang|Berangkat|Terminal Ciawi > Jl. Raya Tajur > Jl. Raya Pajajaran > Jl. Otista > Jl. Ir. H. Djuanda > Jl. Kapten Muslihat > Jl. Veteran > Jl. Gunung Batu > Jl. Sindang Barang > Jl. KH. Abdullah Bin Nuh > Terminal Bubulak|PDF Dishub 2025
TPK-2|Terminal Ciawi – Terminal Bubulak via Baranangsiang|Pulang|Terminal Bubulak > Jl. Sindang Barang > Jl. Gunung Batu > Jl. Veteran > Jl. Perintis Kemerdekaan > Jl. Mall 1 > Jl. Merdeka > Jl. Kapten Muslihat > Jl. Ir. H. Djuanda > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Raya Tajur > Terminal Ciawi|PDF Dishub 2025
TPK-3|Terminal Ciawi – Terminal Bubulak via Lawang Gintung, Suryakancana|Berangkat|Terminal Ciawi > Jl. Raya Tajur > Jl. Raya Pajajaran > Jl. Siliwangi > Jl. Lawang Gintung > Jl. Batutulis > Jl. Pahlawan > Jl. Syarief Bustaman > Jl. Ir. H. Djuanda > Jl. Kapten Muslihat > Jl. Veteran > Jl. Gunung Batu > Jl. Sindang Barang > Jl. KH. Abdullah Bin Nuh > Terminal Bubulak|PDF Dishub 2025
TPK-3|Terminal Ciawi – Terminal Bubulak via Lawang Gintung, Suryakancana|Pulang|Terminal Bubulak > Jl. Sindang Barang > Jl. Gunung Batu > Jl. Veteran > Jl. Perintis Kemerdekaan > Jl. Mall 1 > Jl. Merdeka > Jl. Kapten Muslihat > Jl. Ir. H. Djuanda > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Otista > Jl. Suryakancana > Jl. Siliwangi > Jl. Raya Tajur > Terminal Ciawi|PDF Dishub 2025
TPK-4|Terminal Ciawi – Ciparigi|Berangkat|Ciparigi > Jl. Perum Villa Bogor Indah > Jl. Mandala > Jl. KS. Tubun > Jl. Raya Pajajaran > Jl. Raya Tajur > Terminal Ciawi|PDF Dishub 2025
TPK-4|Terminal Ciawi – Ciparigi|Pulang|Terminal Ciawi > Jl. Raya Tajur > Jl. Raya Pajajaran > Jl. KS. Tubun > Jl. Mandala > Jl. Perum Villa Bogor Indah > Ciparigi|PDF Dishub 2025
TPK-5|Ciparigi – Terminal Merdeka|Berangkat|Ciparigi > Jl. Perum Villa Bogor Indah > Jl. Mandala > Jl. KS. Tubun > Jl. Raya Pajajaran > Warung Jambu > Jl. Jend. A. Yani > Jl. Jend. Sudirman > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Otista > Jl. Ir. H. Djuanda > Jl. Kapten Muslihat > Jl. Perintis Kemerdekaan > Terminal Merdeka|PDF Dishub 2025
TPK-5|Ciparigi – Terminal Merdeka|Pulang|Terminal Merdeka > Jl. Perintis Kemerdekaan > Jl. Mawar > Jl. Merdeka > Jl. Kapten Muslihat > Jl. Ir. H. Djuanda > Jl. Jend. Sudirman > Jl. Pemuda > Jl. Dadali > Jl. Jend. A. Yani > Warung Jambu > Jl. Raya Pajajaran > Jl. KS. Tubun > Jl. Mandala > Jl. Perum Villa Bogor Indah > Ciparigi|PDF Dishub 2025
TPK-6|Terminal Ciawi – Warung Jambu via R.3|Berangkat|Terminal Ciawi > Jl. Terusan Katulampa > Jl. KH. Achmad Syams > Jl. KH. Achmad Adnawijaya > Jl. Raya Pajajaran > Warung Jambu|PDF Dishub 2025
TPK-6|Terminal Ciawi – Warung Jambu via R.3|Pulang|Warung Jambu Timur > Jl. Jend. A. Yani > Jl. Raya Pajajaran > Jl. H. Achmad Sobana > Jl. KH. Achmad Adnawijaya > Jl. KH. Achmad Syams > Jl. Terusan Katulampa > Terminal Ciawi|PDF Dishub 2025
TPK-7|Terminal Baranangsiang – Belanova via Tol Jagorawi|Berangkat|Terminal Baranangsiang > Tol Jagorawi > Belanova|PDF Dishub 2025
TPK-7|Terminal Baranangsiang – Belanova via Tol Jagorawi|Pulang|Belanova > Tol Jagorawi > Terminal Baranangsiang|PDF Dishub 2025
Trayek 01|Cipinang Gading – Perumahan Yasmin|Berangkat|Cipinang Gading > Jl. Soemantadiredja > Cipaku > Jl. Pahlawan > Jl. Empang > Jl. Ir.H. Djuanda > Jl. Paledang > Jl. Kapten Muslihat > Jl. Veteran > Jl. Perintis Kemerdekaan > Terminal Merdeka > Jl. Mawar > Jl. Dr. Sumeru > Jl. Brigjen Saptaji Hadiprawira > Perum Yasmin|PDF Dishub 2025
Trayek 01|Cipinang Gading – Perumahan Yasmin|Pulang|Perum Yasmin > Jl. Brigjen Saptaji Hadiprawira > Jl. Dr. Sumeru > Jl. Mawar > Jl. Merdeka > Jl. MA Salmun > Jl. Mayor Oking > Jl. Kapten Muslihat > Jl. Dewi Sartika > Gg. Mekah > Jl. Gedong Sawah > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Otista > Jl. Suryakancana > Jl. Siliwangi > Jl. Lawang Gintung > Cipaku > Jl. Soemantadiredja > Cipinang Gading|PDF Dishub 2025
Trayek 02|Warung Nangka – Lawang Saketeng / Bogor Trade Mall|Berangkat|Warung Nangka > Rancamaya > Detour Road > Jl. Cipaku > Jl. Pahlawan > Gg. Aut > Bogor Trade Mall|PDF Dishub 2025
Trayek 02|Warung Nangka – Lawang Saketeng / Bogor Trade Mall|Pulang|Bogor Trade Mall > Jl. R. Syarief Bustaman > Jl. Pahlawan > Jl. Cipaku > Detour Road > Rancamaya > Warung Nangka|PDF Dishub 2025
Trayek 03|Cimahpar – Bogor Trade Mall|Berangkat|Cimahpar > Jl. Sancang > Jl. Kumbang > Jl. Lodaya > Jl. Raya Pajajaran > Jl. Otista > Jl. Ir.H. Djuanda > Bogor Trade Mall|PDF Dishub 2025
Trayek 03|Cimahpar – Bogor Trade Mall|Pulang|Bogor Trade Mall > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Pangrango > Jl. Lodaya > Jl. Sancang > Cimahpar|PDF Dishub 2025
Trayek 04|Cimahpar – Warung Jambu (Via Jl. A. Sobana)|Berangkat|Cimahpar > Jl. Tumenggung Wiradiredja > Jl. KH. Achmad Adnawijaya > Jl. H. Achmad Sobana > Jl. Gagalur > Jl. Kresna Raya > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Warung Jambu|PDF Dishub 2025
Trayek 04|Cimahpar – Warung Jambu (Via Jl. A. Sobana)|Pulang|Warung Jambu > Jl. Ahmad Yani > Air Mancur > Jl. Pemuda > Jl. Dadali > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Jl. Kresna Raya > Jl. Gagalur > Jl. A. Sobana > Jl. KH. Achmad Adnawijaya > Jl. Tumenggung Wiradiredja > Cimahpar|PDF Dishub 2025
Trayek 05|Ciheuleut – Bogor Trade Mall|Berangkat|Ciheuleut > Jl. Ciheuleut > Jl. Raya Pajajaran > Jl. Sambu > Baranangsiang > Jl. Otista > Bogor Trade Mall|PDF Dishub 2025
Trayek 05|Ciheuleut – Bogor Trade Mall|Pulang|Bogor Trade Mall > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Ciheuleut > Ciheuleut|PDF Dishub 2025
Trayek 06|Baranangsiang Indah – Ciheuleut – Warung Jambu – Ciparigi|Berangkat|Baranangsiang Indah > Jl. Kol. H. Achmad Syam > Jl. Padi > Ciheuleut > Jl. Ciheuleut Pakuan > Jl. Arzimar 1 > Jl. Gagalur > Jl. Kresna Raya > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Jl. KS Tubun > Pomad > Ciparigi|PDF Dishub 2025
Trayek 06|Baranangsiang Indah – Ciheuleut – Warung Jambu – Ciparigi|Pulang|Ciparigi > Pomad > Jl. KS Tubun > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Jl. Kresna Raya > Jl. Gagalur > Jl. Arzimar 1 > Jl. Ciheuleut Pakuan > Ciheuleut > Jl. Padi > Jl. Kol. H. Achmad Syam > Baranangsiang Indah|PDF Dishub 2025
Trayek 07|Terminal Bubulak – Merdeka – Ciparigi|Berangkat|Terminal Bubulak > Jl. KH. Abdullah Bin Nuh > Jl. Dr. Saptaji Hadiprawira > Jl. Dr. Sumeru > Jl. Mawar > Jl. Merdeka > Jl. RE Martadinata > Jl. Pemuda > Jl. Dadali > Warung Jambu > Simpang Talang > Jl. Raya Pemda Kd. Halang > Ciparigi|PDF Dishub 2025
Trayek 07|Terminal Bubulak – Merdeka – Ciparigi|Pulang|Ciparigi > Jl. Raya Pemda Kd. Halang > Simpang Talang > Warung Jambu > Jl. Jend. A. Yani > Jl. Jend. Sudirman > Jl. Pengadilan > Jl. Dewi Sartika > Jl. Kapten Muslihat > Jl. Perintis Kemerdekaan > Terminal Merdeka > Jl. Mawar > Jl. Dr. Sumeru > Jl. Brigjen Saptaji Hadiprawira > Jl. KH. Abdullah Bin Nuh > Terminal Bubulak|PDF Dishub 2025
Trayek 08|Taman Pajajaran – Bantar Kemang – Terminal Merdeka|Berangkat|Taman Pajajaran > Simp. Bantar Kemang > Jl. Durian Raya > Jl. Raya Pajajaran > Jl. Siliwangi > Jl. Lawang Gintung > Jl. Pahlawan > Jl. Empang > Jl. Ir.H. Djuanda > Jl. Paledang > Jl. Veteran > Jl. Perintis Kemerdekaan > Terminal Merdeka|PDF Dishub 2025
Trayek 08|Taman Pajajaran – Bantar Kemang – Terminal Merdeka|Pulang|Terminal Merdeka > Jl. Dr. Semeru > Jl. Mawar > Jl. Merdeka > Jl. MA Salmun > Jl. Mayor Oking > Jl. Kapten Muslihat > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Otista > Jl. Suryakencana > Jl. Siliwangi > Jl. Raya Pajajaran > Jl. Durian Raya > Simp. Bantar Kemang > Taman Pajajaran|PDF Dishub 2025
Trayek 09|Baranangsiang Indah – Pasar Baru Bogor|Berangkat|Baranangsiang Indah > Jl. Kol. H. Achmad Syam > Jl. Baranangsiang Indah > Jl. Pajajaran Indah V > Jl. Pajajaran Indah > Jl. Raya Pajajaran > Jl. Sambu > Jl. Bangka > Jl. Otista > Pasar Baru Bogor|PDF Dishub 2025
Trayek 09|Baranangsiang Indah – Pasar Baru Bogor|Pulang|Pasar Baru Bogor > Jl. Roda > Gg. Aut > Jl. Siliwangi > Jl. Sukasari III > Jl. Raya Pajajaran > Jl. Pajajaran Indah > Jl. Pajajaran Indah V > Jl. Baranangsiang Indah > Jl. Kol. H. Achmad Syam > Baranangsiang Indah|PDF Dishub 2025
Trayek 10|Cimanggu Permai – Pasar Anyar|Berangkat|Cimanggu Permai > Jl. Cimanggu > Jl. Merdeka > Jl. MA Salmun > Jl. Mayor Oking > Jl. Kapten Muslihat > Jl. Dewi Sartika > Pasar Anyar|PDF Dishub 2025
Trayek 10|Cimanggu Permai – Pasar Anyar|Pulang|Pasar Anyar > Jl. Pengadilan > Jl. Jend. Sudirman > Jl. RE Martadinata > Jl. Cimanggu > Cimanggu Permai|PDF Dishub 2025
Trayek 11|Curug – Taman Cimanggu – Pasar Anyar|Berangkat|Curug > Jl. Curug Indah > Jl. Curug Mekar > Jl. KH. Abdullah Bin Nuh > Jl. Johar > Jl. Taman Cimanggu > Jl. Perikanan Darat > Simp. Warung Legok > Jl. Tentara Pelajar > Jl. Merdeka > Jl. MA Salmun > Jl. Mayor Oking > Jl. Kapten Muslihat > Jl. Dewi Sartika > Pasar Anyar|PDF Dishub 2025
Trayek 11|Curug – Taman Cimanggu – Pasar Anyar|Pulang|Pasar Anyar > Jl. Pengadilan > Jl. Jend. Sudirman > Jl. RE Martadinata > Jl. Tentara Pelajar > Simp. Warung Legok > Jl. Perikanan Darat > Jl. Taman Cimanggu > Jl. Johar > Jl. KH. Abdullah Bin Nuh > Jl. Curug Mekar > Jl. Curug Indah > Curug|PDF Dishub 2025
Trayek 12|Terminal Bubulak – Pabuaran – Cimanggu – Pasar Anyar|Berangkat|Terminal Bubulak > Jl. KH. Abdullah Bin Nuh > Jl. Brigjen Saptaji Hadiprawira > Yasmin > Pabuaran Poncol > Warung Legok > Jl. Tentara Pelajar > Jl. Merdeka > Jl. MA Salmun > Jl. Mayor Oking > Jl. Kapten Muslihat > Jl. Dewi Sartika > Pasar Anyar|PDF Dishub 2025
Trayek 12|Terminal Bubulak – Pabuaran – Cimanggu – Pasar Anyar|Pulang|Pasar Anyar > Jl. Pengadilan > Jl. Jend. Sudirman > Jl. RE Martadinata > Jl. Tentara Pelajar > Warung Legok > Pabuaran Poncol > Yasmin > Jl. Brigjen Saptaji Hadiprawira > Jl. KH. Abdullah Bin Nuh > Terminal Bubulak|PDF Dishub 2025
Trayek 13|Mutiara Bogor Raya – Bogor Trade Mall|Berangkat|Mutiara Bogor Raya > Jl. Parung Banteng > Jl. Rambutan > Simp. Bantar Kemang > Jl. Durian Raya > Jl. Raya Pajajaran > Jl. Sambu > Jl. Bangka > Jl. Otista > Jl. Ir.H. Djuanda > Bogor Trade Mall|PDF Dishub 2025
Trayek 13|Mutiara Bogor Raya – Bogor Trade Mall|Pulang|Bogor Trade Mall > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Durian Raya > Simp. Bantar Kemang > Jl. Rambutan > Jl. Parung Banteng > Mutiara Bogor Raya|PDF Dishub 2025
Trayek 14|Sukasari – Pasir Kuda – Terminal Bubulak|Berangkat|Sukasari > Jl. Lawang Gintung > Jl. Pahlawan > Jl. Layungsari > Jl. Sadane > Jl. R. Aria Suriawinata > Jl. R. Aria Surialaga > Jl. RE Abdullah > Jl. Mayjen Ishak Djuarsa > Jl. Letjen Ibrahim Adjie > Jl. KH Abdullah Bin Nuh > Terminal Bubulak|PDF Dishub 2025
Trayek 14|Sukasari – Pasir Kuda – Terminal Bubulak|Pulang|Terminal Bubulak > Jl. KH Abdullah Bin Nuh > Jl. Letjen Ibrahim Adjie > Jl. Mayjen Ishak Djuarsa > Jl. RE Abdullah > Jl. R. Aria Surialaga > Jl. R. Aria Suriawinata > Jl. Sadane > Jl. Layungsari > Jl. Pahlawan > Jl. Batutulis > Jl. Siliwangi > Sukasari|PDF Dishub 2025
Trayek 15|Terminal Merdeka – Situgede|Berangkat|Terminal Merdeka > Jl. Perintis Kemerdekaan > Simpang Mawar > Jl. Dr. Semeru > Jl. Darul Qur'an > Jl. Sindang Barang > Jl. Ibrahim Adji > Jl. KH Abdullah Bin Nuh > Jl. Cifor > Jl. Rawajaha > Situgede|PDF Dishub 2025
Trayek 15|Terminal Merdeka – Situgede|Pulang|Situgede > Jl. Rawajaha > Jl. Cifor > Jl. KH Abdullah Bin Nuh > Jl. Ibrahim Adji > Jl. Sindang Barang > Jl. Darul Qur'an > Jl. Dr. Semeru > Jl. Mawar > Jl. Merdeka > Jl. Kapten Muslihat > Jl. Perintis Kemerdekaan > Terminal Merdeka|PDF Dishub 2025
Trayek 16|Mayor Oking (Stasiun KA) – Terminal Bubulak|Berangkat|Stasiun Bogor > Jl. Kapten Muslihat > Jl. Perintis Kemerdekaan > Terminal Merdeka > Jl. Dr. Sumeru > Jl. Darul Qur'an > Jl. Sindang Barang > Jl. Sindang Barang Pilar I > Jl. KH Abdullah Bin Nuh > Terminal Bubulak|PDF Dishub 2025
Trayek 16|Mayor Oking (Stasiun KA) – Terminal Bubulak|Pulang|Terminal Bubulak > Jl. KH Abdullah Bin Nuh > Jl. Sindang Barang Pilar I > Jl. Sindang Barang > Jl. Darul Qur'an > Jl. Dr. Sumeru > Jl. Mawar > Jl. Merdeka > Jl. MA Salmun > Jl. Mayor Oking > Stasiun Bogor|PDF Dishub 2025
Trayek 17|Salabenda – Pasar Anyar|Berangkat|Pasar Anyar > Jl. Pengadilan > Jl. Jend. Sudirman > Jl. Pemuda > Kebon Pedes > Jl. Soleh Iskandar > Salabenda|PDF Dishub 2025
Trayek 17|Salabenda – Pasar Anyar|Pulang|Salabenda > Jl. Soleh Iskandar > Kebon Pedes > Jl. Pemuda > Jl. Heulang > Jl. Jend. A. Yani > Jl. Jend. Sudirman > Jl. Sawojajar > Jl. Dewi Sartika > Pasar Anyar|PDF Dishub 2025
Trayek 18|Villa Mutiara – Pasar Anyar|Berangkat|Pasar Anyar > Jl. Pengadilan > Jl. Jend. Sudirman > Jl. Pemuda > Kebon Pedes > Jl. KH. Soleh Iskandar > Jl. Kayumanis > Jl. Setu Asem > Villa Mutiara|PDF Dishub 2025
Trayek 18|Villa Mutiara – Pasar Anyar|Pulang|Villa Mutiara > Setu Asem > Jl. Kayumanis > Jl. KH. Soleh Iskandar > Kebon Pedes > Jl. Pemuda > Jl. Heulang > Jl. Jend. A. Yani > Jl. Jend. Sudirman > Jl. Sawojajar > Jl. Dewi Sartika > Pasar Anyar|PDF Dishub 2025
Trayek 19|Bina Marga – Tanah Baru – Pomad (Ciluar)|Berangkat|Bina Marga > Jl. Bina Marga > Jl. Padi > Jl. Kol. H. Achmad Syam > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Jl. Tumenggung Wiradiredja > Jl. Pangeran Sogiri > Tanah Baru > Pomad|PDF Dishub 2025
Trayek 19|Bina Marga – Tanah Baru – Pomad (Ciluar)|Pulang|Pomad > Tanah Baru > Jl. Pangeran Sogiri > Jl. R. Kan An > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Jl. Padi > Jl. Bina Marga > Bina Marga|PDF Dishub 2025
Trayek 20|Bina Marga – Pomad (Ciluar) Via Jl. Rd. Hanafiah, Rambay|Berangkat|Bina Marga > Jl. Bina Marga > Jl. Padi > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Jl. Tumenggung Wiradiredja > Jl. Rd. Hanafiah > Jl. Rd. Koyong > Rambay > Jl. KS Tubun > Pomad|PDF Dishub 2025
Trayek 20|Bina Marga – Pomad (Ciluar) Via Jl. Rd. Hanafiah, Rambay|Pulang|Pomad > Jl. KS Tubun > Rambay > Jl. Rd. Koyong > Jl. Rd. Hanafiah > Jl. Tumenggung Wiradiredja > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Jl. Padi > Jl. Bina Marga > Bina Marga|PDF Dishub 2025
Trayek 21|Mulyaharja – Lawang Saketeng / Bogor Trade Mall|Berangkat|Mulyaharja > Cibeureum > Jl. Aria Suriawinata > Jl. R. Syarief Bustaman > Gg. Aut > Bogor Trade Mall|PDF Dishub 2025
Trayek 21|Mulyaharja – Lawang Saketeng / Bogor Trade Mall|Pulang|Bogor Trade Mall > Jl. R. Syarief Bustaman > Jl. Aria Suriawinata > Cibeureum > Mulyaharja|PDF Dishub 2025
Trayek 22|Terminal Bubulak – Kencana|Berangkat|Terminal Bubulak > Jl. R.1 > Jl. KH. Abdullah Bin Nuh > Jl. Soleh Iskandar > Jl. Kayumanis > Jl. Mekar Wangi > Kencana|PDF Dishub 2025
Trayek 22|Terminal Bubulak – Kencana|Pulang|Kencana > Jl. Mekarwangi > Jl. Kayumanis > Jl. Soleh Iskandar > Jl. KH. Abdullah Bin Nuh > Jl. R.1 > Terminal Bubulak|PDF Dishub 2025
Trayek 23|Taman Griya Kencana – Pasar Anyar|Berangkat|Taman Griya Kencana > Jl. Kencana > Jl. Bukit Cimanggu Vila > Jl. Soleh Iskandar > Jl. Kebon Pedes > Jl. Pemuda > Jl. Heulang > Jl. Jend. A. Yani > Jl. Jend. Sudirman > Jl. Sawojajar > Jl. Dewi Sartika > Pasar Anyar|PDF Dishub 2025
Trayek 23|Taman Griya Kencana – Pasar Anyar|Pulang|Pasar Anyar > Jl. Pengadilan > Jl. Jend. Sudirman > Jl. Pemuda > Jl. Kebon Pedes > Jl. Soleh Iskandar > Jl. Bukit Cimanggu Vila > Jl. Kencana > Taman Griya Kencana|PDF Dishub 2025
Trayek 24|Pasar Anyar – Pondok Rumput|Berangkat|Pondok Rumput > Jl. RE Martadinata > Air Mancur > Jl. Jend. Sudirman > Jl. Sawojajar > Jl. Dewi Sartika > Pasar Anyar|PDF Dishub 2025
Trayek 24|Pasar Anyar – Pondok Rumput|Pulang|Pasar Anyar > Jl. Dewi Sartika > Jl. Pengadilan > Jl. Jend. Sudirman > Air Mancur > Jl. RE Martadinata > Pondok Rumput|PDF Dishub 2025
Trayek 25|Bogor Trade Mall – Taman Kencana – Warung Jambu|Berangkat|Bogor Trade Mall > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Salak > Taman Kencana > Jl. Ciremai > Jl. Ciremai Ujung > Pasar Jambu Dua > Warung Jambu|PDF Dishub 2025
Trayek 25|Bogor Trade Mall – Taman Kencana – Warung Jambu|Pulang|Warung Jambu Timur > Jl. KH. Achmad Adnawijaya > Jl. H. Achmad Sobana > Jl. Raya Pajajaran > Simpang Marwan > Jl. Lodaya > Jl. Raya Pajajaran > Jl. Otista > Jl. Ir.H. Djuanda > Bogor Trade Mall|PDF Dishub 2025
Trayek 26|Terminal Merdeka – Vila Mutiara Via Cijahe|Berangkat|Terminal Merdeka > Jl. Dr. Sumeru > Jl. Brigjen Saptaji Hadiprawira > Cijahe > Jl. KH Abdullah Bin Nuh > Simpang Curug Mekar > Jl. Curug > Cideres > Perum Bogor Country > Jl. Bojong Neros > Bondol > Jl. Kayumanis > Simpang SDN Kukupu > Setu Asem > Villa Mutiara|PDF Dishub 2025
Trayek 26|Terminal Merdeka – Vila Mutiara Via Cijahe|Pulang|Villa Mutiara > Setu Asem > Jl. Kayumanis > Jl. KH. Soleh Iskandar > Bondol > Jl. Bojong Neros > Perum Bogor Country > Cideres > Jl. Curug > Simpang Curug > Jl. KH Abdullah Bin Nuh > Cijahe > Jl. Brigjen Saptaji Hadiprawira > Jl. Dr. Sumeru > Jl. Mawar > Terminal Merdeka|PDF Dishub 2025
Trayek 27|Buntar (SMKN4) – Sukasari Via Cipaku|Berangkat|Jl. Buntar > Jl. Lebak Nangka > Jl. Raya Dekeng > Jl. Raya Cipaku > Jl. Batutulis > Jl. Siliwangi > Sukasari|PDF Dishub 2025
Trayek 27|Buntar (SMKN4) – Sukasari Via Cipaku|Pulang|Sukasari > Jl. Siliwangi > Jl. Lawang Gintung > Jl. Raya Cipaku > Jl. Raya Dekeng > Jl. Lebak Nangka > Jl. Buntar|PDF Dishub 2025
Trayek 28|Pabuaran – Lawang Saketeng / Bogor Trade Mall|Berangkat|Pabuaran > Jl. Pamoyanan > Jl. Raya Cipaku > Jl. Lawang Gintung > Jl. Batutulis > Jl. Warung Bandrek > Gg. Aut > Pasar Padasuka > Jl. Lawang Saketeng|PDF Dishub 2025
Trayek 28|Pabuaran – Lawang Saketeng / Bogor Trade Mall|Pulang|Jl. Lawang Saketeng > Jl. R. Syarief Bustaman > Jl. Pahlawan > Jl. Batutulis > Jl. Siliwangi > Jl. Lawang Gintung > Jl. Cipaku > Jl. Pamoyanan > Pabuaran|PDF Dishub 2025
Trayek 29|Pabuaran – Terminal Merdeka|Berangkat|Pabuaran > Jl. Bogor Nirwana Residence > Jl. Pahlawan > Jl. Syarief Bustaman > Jl. Ir.H. Djuanda > Jl. Paledang > Jl. Kapten Muslihat > Jl. Perintis Kemerdekaan > Terminal Merdeka|PDF Dishub 2025
Trayek 29|Pabuaran – Terminal Merdeka|Pulang|Terminal Merdeka > Jl. Mawar > Jl. Merdeka > Jl. MA Salmun > Jl. Mayor Oking > Stasiun Bogor > Jl. Kapten Muslihat > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Raya Pajajaran > Jl. Otto Iskandardinata > Jl. Suryakancana > Jl. Siliwangi > Jl. Lawang Gintung > Jl. Pahlawan > Jl. Bogor Nirwana Residence > Pabuaran|PDF Dishub 2025
Trayek 30|Warung Jambu – BTM|Berangkat|Warung Jambu Timur > Jl. Raya Pajajaran > Jl. Kumbang > Jl. Lodaya > Jl. Raya Pajajaran > Jl. Otista > Jl. Ir.H. Djuanda > Bogor Trade Mall|PDF Dishub 2025
Trayek 30|Warung Jambu – BTM|Pulang|Bogor Trade Mall > Jl. Ir.H. Djuanda > Jl. Jalak Harupat > Jl. Pangrango > Jl. Raya Pajajaran > Jl. H. Ahmad Sobana > Jl. Gagalur > Jl. Kresna Raya > Jl. KH. Achmad Adnawijaya (Pandu Raya) > Warung Jambu|PDF Dishub 2025
"""

# samain tulisan nama jalan (huruf kecil, buang jl/raya, ejaan beda jadi satu)
def norm(s):
    s = str(s).lower()
    s = re.sub(r"\(.*?\)", " ", s)
    for a, b in (("djuanda", "juanda"), ("surya kencana", "suryakencana"), ("suryakancana", "suryakencana"),
                 ("sumeru", "semeru"), ("soleh", "sholeh"), ("abdulah", "abdullah"), ("sililwangi", "siliwangi")):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\bjend\b", "jenderal", s)
    s = re.sub(r"\bgg\b", "gang", s)
    words = [w for w in s.split() if w not in ("jl", "jalan", "raya")]
    out, buf = [], ""
    for w in words:
        if len(w) == 1 and w.isalpha():
            buf += w
        else:
            if buf:
                out.append(buf); buf = ""
            out.append(w)
    if buf:
        out.append(buf)
    return " ".join(out)

# konversi wgs84 ke utm
to_utm = QgsCoordinateTransform(WGS84, WORK_CRS, QgsProject.instance())

def reproj(layer):
    return processing.run("native:reprojectlayer",
                          {"INPUT": layer, "TARGET_CRS": WORK_CRS, "OUTPUT": "memory:"})["OUTPUT"]

# hapus layer lama biar file ga ke-lock
for nm in ("trayek_snapped", "kepadatan_trayek", "osm_jalan"):
    for l in QgsProject.instance().mapLayersByName(nm):
        QgsProject.instance().removeMapLayer(l.id())

# unduh jalan osm lewat overpass, dilewati kalau cache masih ada
S, W, N, E = BBOX_SWNE
marker = ROADS_PATH + ".bbox"
need = (not os.path.exists(ROADS_PATH) or not os.path.exists(marker)
        or open(marker).read().strip() != str(BBOX_SWNE))
if need:
    print("Download jalan OSM (bbox besar, tunggu beberapa menit)...")
    q = f'[out:json][timeout:300];way["highway"~"^({HIGHWAY})$"]({S},{W},{N},{E});out geom;'
    js, last = None, None
    for url in OVERPASS:
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": q}).encode(),
                                         headers={"User-Agent": "NAIK-SIG-IPB"})
            with urllib.request.urlopen(req, timeout=360) as r:
                js = json.loads(r.read().decode())
            break
        except Exception as ex:
            last = ex
            print("Overpass gagal di", url, ":", ex)
    if js is None:
        raise Exception("Semua server Overpass gagal: " + str(last))
    feats = []
    for el in js.get("elements", []):
        if el.get("type") != "way" or "geometry" not in el:
            continue
        coords = [[p["lon"], p["lat"]] for p in el["geometry"]]
        if len(coords) < 2:
            continue
        t = el.get("tags", {})
        ow = t.get("oneway")
        if ow in ("yes", "true", "1"):
            ow = "yes"
        elif ow in ("-1", "reverse"):
            ow = "-1"
        elif ow is None and t.get("junction") == "roundabout":
            ow = "yes"
        else:
            ow = "no"
        feats.append({"type": "Feature",
                      "properties": {"osm_id": el["id"], "name": t.get("name"),
                                     "highway": t.get("highway"), "oneway": ow},
                      "geometry": {"type": "LineString", "coordinates": coords}})
    with open(ROADS_PATH, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)
    open(marker, "w").write(str(BBOX_SWNE))
    print("Jumlah way:", len(feats))
else:
    print("Pakai cache jalan:", ROADS_PATH)

# muat jalan, lalu ubah ke utm
roads = QgsVectorLayer(ROADS_PATH, "osm_jalan", "ogr")
if not roads.isValid() or roads.featureCount() == 0:
    raise Exception("Layer jalan kosong. Hapus " + ROADS_PATH + " lalu Run ulang.")
roads_utm = reproj(roads)

# koreksi osm: ruas pajajaran utara yang salah ditandai satu arah dijadikan dua arah
_rect = to_utm.transformBoundingBox(QgsRectangle(106.8040, -6.6017, 106.8056, -6.5953))
_oi = roads_utm.fields().indexFromName("oneway")
_fix = 0
roads_utm.startEditing()
for _f in roads_utm.getFeatures(QgsFeatureRequest().setFilterRect(_rect)):
    _nm = _f["name"] if isinstance(_f["name"], str) else ""
    if (_f["oneway"] == "yes" and _f["highway"] in ("trunk", "trunk_link", "primary")
            and norm(_nm) in ("pajajaran", "") and _rect.contains(_f.geometry().boundingBox())):
        roads_utm.changeAttributeValue(_f.id(), _oi, "no")
        _fix += 1
roads_utm.commitChanges()
print(f"Koreksi satu arah Pajajaran: {_fix} ruas dijadikan dua arah")

# indeks nama jalan (sudah dinormalisasi) ke garis-garisnya
name_idx = defaultdict(list)
name_orig = defaultdict(set)
for f in roads_utm.getFeatures():
    nm = f["name"]
    if isinstance(nm, str) and nm.strip():
        k = norm(nm)
        if k:
            name_idx[k].append(f.geometry())
            name_orig[k].add(nm.strip())
print(f"{roads.featureCount()} ruas jalan, {len(name_idx)} nama jalan unik")

# cek titik manual jatuh dekat jalan atau nggak
if MANUAL_POINTS:
    _ridx = QgsSpatialIndex(roads_utm.getFeatures())
    print("\nCek MANUAL_POINTS (jarak ke jalan OSM terdekat):")
    for _nm, (_la, _lo) in MANUAL_POINTS.items():
        _pt = to_utm.transform(QgsPointXY(_lo, _la))
        _near = _ridx.nearestNeighbor(_pt, 1)
        if _near:
            _f = roads_utm.getFeature(_near[0])
            _d = _f.geometry().distance(QgsGeometry.fromPointXY(_pt))
            print(f"  {_nm:22s}: {_d:6.0f} m dari '{_f['name']}'" + ("   <-- JAUH, cek koordinat" if _d > 100 else ""))
    print()

# cocokkan nama di pdf ke nama jalan osm (persis, mengandung, atau mirip)
def street_geoms(token, strict):
    t = norm(token)
    scored = {}
    for cand in [t] + [norm(a) for a in STREET_ALIAS.get(t, [])]:
        for nm in name_idx:
            if nm == cand:
                s = 1.0
            elif t in EXACT_ONLY:
                continue
            elif (" " + cand + " ") in (" " + nm + " "):
                s = 0.95
            elif len(nm) >= 5 and nm not in GENERIC_NAMES and (" " + nm + " ") in (" " + cand + " "):
                s = 0.93
            elif strict:
                continue
            else:
                sm = difflib.SequenceMatcher(None, cand, nm)
                if sm.quick_ratio() < 0.86:
                    continue
                s = sm.ratio()
            if s >= (0.93 if strict else 0.86):
                scored[nm] = max(scored.get(nm, 0), s)
    if not scored:
        return [], []
    top = max(scored.values())
    keys = [nm for nm, s in scored.items() if s == 1.0] if top == 1.0 else \
           [nm for nm, s in scored.items() if s >= top - 0.03]
    if len(keys) > MAX_NAMES:
        return [], []
    return [g for k in keys for g in name_idx[k]], sorted({n for k in keys for n in name_orig[k]})

try:
    place_cache = json.load(open(PLACE_CACHE, encoding="utf-8"))
except Exception:
    place_cache = {}

# cari titik tempat: titik manual dulu, kalau ga ada baru nominatim (disimpan di cache)
def geocode(token):
    if token in MANUAL_POINTS:
        lat, lon = MANUAL_POINTS[token]
        return to_utm.transform(QgsPointXY(lon, lat))
    q = re.sub(r"\(.*?\)", " ", token).replace("Simp.", "Simpang").strip()
    if place_cache.get(q) is None:
        res = None
        for suffix in (", Bogor", ", Kota Bogor", ", Kabupaten Bogor", ""):
            params = {"q": q + suffix, "format": "json", "limit": 1,
                      "viewbox": f"{W},{N},{E},{S}", "bounded": 1}
            try:
                req = urllib.request.Request(NOMINATIM + "?" + urllib.parse.urlencode(params),
                                             headers={"User-Agent": "NAIK-SIG-IPB"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    arr = json.loads(r.read().decode())
                if arr:
                    res = [float(arr[0]["lat"]), float(arr[0]["lon"])]
            except Exception as ex:
                print("  geocode error", q + suffix, ex)
            time.sleep(1.1)
            if res:
                break
        if res:
            place_cache[q] = res
            json.dump(place_cache, open(PLACE_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
        print("  geocode:", q, "->", res)
    v = place_cache.get(q)
    return to_utm.transform(QgsPointXY(v[1], v[0])) if v else None

_res = {}
# tentukan token itu jalan atau titik tempat
def resolve(token):
    if token in _res:
        return _res[token]
    low = token.lower().strip()
    is_jl = low.startswith("jl") or low.startswith("jalan")
    is_place = low.startswith(PLACE_PREFIX) and norm(token) not in STREET_ALIAS
    out = None
    if token in MANUAL_POINTS:
        p = geocode(token)
        out = {"kind": "point", "pt": p, "name": token, "osm": []}
    elif not is_place:
        g, osm_names = street_geoms(token, strict=not is_jl)
        if g:
            out = {"kind": "street", "geoms": g, "name": token, "osm": osm_names}
    if out is None:
        p = geocode(token)
        if p:
            out = {"kind": "point", "pt": p, "name": token, "osm": []}
    _res[token] = out
    return out

# titik di kumpulan garis yang paling dekat ke satu titik
def nearest_on(geoms, pt):
    gp = QgsGeometry.fromPointXY(pt)
    best = (None, 1e18)
    for g in geoms:
        d = g.distance(gp)
        if d < best[1]:
            best = (g.nearestPoint(gp).asPoint(), d)
    return best

# titik perpotongan dua jalan (toleransi 30 m)
def best_junction(A, B, cur, limit=None):
    limit = MAX_LINK_M if limit is None else limit
    cands = []
    for ga in A:
        bb = ga.boundingBox()
        bb.grow(JUNCTION_TOL)
        for gb in B:
            if bb.intersects(gb.boundingBox()) and ga.distance(gb) <= JUNCTION_TOL:
                cands.append(ga.nearestPoint(gb).asPoint())
    if not cands:
        best = None
        for ga in A:
            for gb in B:
                d = ga.distance(gb)
                if best is None or d < best[0]:
                    best = (d, ga.nearestPoint(gb).asPoint())
        return best[1] if best and best[0] <= limit else None
    if cur is None:
        return cands[0]
    return min(cands, key=lambda p: p.distance(cur))

# jarak terdekat antar dua kelompok jalan
def street_gap(A, B):
    return min(ga.distance(gb) for ga in A for gb in B)

# panjang garis
def plen(pts):
    return sum(pts[k].distance(pts[k + 1]) for k in range(len(pts) - 1))

# susun waypoint satu rute dari perpotongan jalan berurutan, token bermasalah dicatat
def build_waypoints(tokens):
    LAST_INFO.clear()
    wl, notes, loncat = [], [], []
    prev, cur, prev_raw = None, None, None
    for t in tokens:
        if t == prev_raw:
            continue
        prev_raw = t
        if t in IGNORE_TOKENS:
            LAST_INFO.append("simpang_dilewati:" + t)
            continue
        tk = resolve(t)
        if tk is None:
            notes.append("tidak_ketemu:" + t)
            continue
        if prev is None:
            prev = tk
            if tk["kind"] == "point":
                wl.append((tk["pt"], t))
                cur = tk["pt"]
            continue
        if prev["kind"] == "point" and tk["kind"] == "point":
            wl.append((tk["pt"], t)); cur = tk["pt"]; prev = tk
        elif prev["kind"] == "point" and tk["kind"] == "street":
            p, d = nearest_on(tk["geoms"], prev["pt"])
            if p is None or d > MAX_BRIDGE:
                notes.append("jauh:" + t); continue
            if d > MAX_LINK_M:
                loncat.append("loncat:" + t)
            wl.append((p, t)); cur = p; prev = tk
        elif prev["kind"] == "street" and tk["kind"] == "point":
            p, d = nearest_on(prev["geoms"], tk["pt"])
            if p is None or d > MAX_BRIDGE:
                notes.append("jauh:" + t); continue
            if d > MAX_LINK_M:
                loncat.append("loncat:" + t)
            if (t in DROP_JUNCTION_BEFORE and prev["name"] == "Jl. Ir.H. Djuanda"
                    and wl and wl[-1][1].endswith("/" + prev["name"])):
                wl.pop()
            if prev["name"] not in NO_STREET_ANCHOR.get(t, ()):
                wl.append((p, prev["name"]))
            wl.append((tk["pt"], t)); cur = tk["pt"]; prev = tk
        else:
            j = best_junction(prev["geoms"], tk["geoms"], cur)
            if j is None:
                gap_m = round(street_gap(prev["geoms"], tk["geoms"]))
                info = "%s (celah %d m; %s -> %s)" % (t, gap_m, "|".join(prev["osm"][:2]), "|".join(tk["osm"][:2]))
                p = best_junction(prev["geoms"], tk["geoms"], cur, MAX_BRIDGE)
                if p is None:
                    notes.append("tidak_nyambung:" + info)
                    prev = tk
                    continue
                loncat.append("loncat:" + info)
                j = p
            wl.append((j, prev["name"] + "/" + t)); cur = j; prev = tk
    clean, labels = [], []
    for p, lb in wl:
        if not clean or clean[-1].distance(p) > 1.0:
            clean.append(p); labels.append(lb)
    return clean, notes, loncat, labels

# nama osm tiap token, buat kolom lintasan
def osm_label(token):
    if token in IGNORE_TOKENS:
        return None
    res = resolve(token)
    if res is None:
        return token + " [TIDAK KETEMU]"
    if res["kind"] == "street":
        return " / ".join(res["osm"])
    return token + " [titik geocode]"

def osm_lintasan(jalur):
    out_l = []
    for t in [x.strip() for x in jalur.split(">")]:
        lb = osm_label(t)
        if lb is None:
            continue
        if not out_l or out_l[-1] != lb:
            out_l.append(lb)
    return " > ".join(out_l)

# bangun waypoint semua rute
routes = []
for line in DATA.strip().splitlines():
    kode, nama, arah, jalur, sumber = [x.strip() for x in line.split("|")]
    tokens = [t.strip() for t in jalur.split(">")]
    print(f"Waypoint {kode} {arah} ...")
    wps, notes, loncat, labels = build_waypoints(tokens)
    info = list(LAST_INFO)
    routes.append({"kode": kode, "nama": nama, "arah": arah, "jalur": jalur,
                   "sumber": sumber, "wps": wps, "notes": notes, "loncat": loncat,
                   "labels": labels, "ntok": len(tokens), "info": info})

all_pts, spans = [], []
for r in routes:
    spans.append((len(all_pts), len(all_pts) + len(r["wps"])))
    all_pts += r["wps"]
print(f"Total waypoint: {len(all_pts)}. Bangun graph jalan...")

# graf jalan seluruh jaringan osm (patuh satu arah atau dua arah)
_cache = {}
def get_graph(oneway):
    if oneway not in _cache:
        idx = roads_utm.fields().indexFromName("oneway") if oneway else -1
        d = QgsVectorLayerDirector(roads_utm, idx, "yes", "-1", "no",
                                   QgsVectorLayerDirector.DirectionBoth)
        d.addStrategy(QgsNetworkDistanceStrategy())
        b = QgsGraphBuilder(roads_utm.crs())
        tied = d.makeGraph(b, all_pts)
        _cache[oneway] = (b.graph(), tied)
    return _cache[oneway]

# strategi biaya: jarak dikali bobot jenis jalan
IDX_NAMA = roads_utm.fields().indexFromName("name")
class BobotSK(QgsNetworkStrategy):
    def __init__(self, sk):
        super().__init__()
        self.sk = sk
    def requiredAttributes(self):
        return [IDX_NAMA]
    def cost(self, distance, feature):
        nm = feature.attribute(IDX_NAMA)
        k = norm(nm) if isinstance(nm, str) else ""
        if k in self.sk:
            w = BOBOT_SK
        elif "gang" in k.split():
            w = BOBOT_GANG
        else:
            w = BOBOT_LAIN
        return distance * w

# nama jalan osm yang disebut di daftar sk satu rute
def sk_names(jalur):
    ks = set()
    for t in [x.strip() for x in jalur.split(">")]:
        if t in IGNORE_TOKENS:
            continue
        res = resolve(t)
        if res and res["kind"] == "street":
            ks |= {norm(n) for n in res["osm"]}
    return ks

# graf berbobot khusus satu rute, titik tied dihitung ulang
def graf_bobot(oneway, pts, sk):
    idx = roads_utm.fields().indexFromName("oneway") if oneway else -1
    d = QgsVectorLayerDirector(roads_utm, idx, "yes", "-1", "no",
                               QgsVectorLayerDirector.DirectionBoth)
    d.addStrategy(BobotSK(sk))
    b = QgsGraphBuilder(roads_utm.crs())
    tied = d.makeGraph(b, pts)
    return b.graph(), tied

# jalur terpendek (dijkstra) antara dua waypoint
def shortest(graph, a, b):
    ia, ib = graph.findVertex(a), graph.findVertex(b)
    if ia == -1 or ib == -1:
        return None
    if ia == ib:
        return [graph.vertex(ia).point()]
    tree, _ = QgsGraphAnalyzer.dijkstra(graph, ia, 0)
    if tree[ib] == -1:
        return None
    pts, cur = [graph.vertex(ib).point()], ib
    while cur != ia:
        cur = graph.edge(tree[cur]).fromVertex()
        pts.append(graph.vertex(cur).point())
    return pts[::-1]

# layer hasil rute
out = QgsVectorLayer("LineString?crs=EPSG:32748", "trayek_snapped", "memory")
pr = out.dataProvider()
pr.addAttributes([
    QgsField("kode_trayek", QVariant.String), QgsField("nama_trayek", QVariant.String),
    QgsField("arah", QVariant.String), QgsField("lintasan", QVariant.String),
    QgsField("lintasan_pdf", QVariant.String),
    QgsField("panjang_m", QVariant.Double), QgsField("max_snap_m", QVariant.Double),
    QgsField("status", QVariant.String),
])
out.updateFields()

# waypoint yang nempel ke potongan jalan terpisah dipindah ke jaringan utama (maks 150 m)
def retie_ke_jaringan_utama():
    g2, t2 = get_graph(False)
    n = g2.vertexCount()
    parent = list(range(n))
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for ei in range(g2.edgeCount()):
        ed = g2.edge(ei)
        a, b = find(ed.fromVertex()), find(ed.toVertex())
        if a != b:
            parent[a] = b
    size = {}
    for i in range(n):
        ri = find(i)
        size[ri] = size.get(ri, 0) + 1
    root = max(size, key=size.get)
    main = [i for i in range(n) if find(i) == root]
    xs = [g2.vertex(i).point().x() for i in main]
    ys = [g2.vertex(i).point().y() for i in main]
    print(f"Jaringan jalan: {len(size)} komponen, utama {len(main)}/{n} simpul")
    repl = {}
    for k, tp in enumerate(t2):
        vid = g2.findVertex(tp)
        if vid == -1 or find(vid) == root:
            continue
        x, y = tp.x(), tp.y()
        q = min(range(len(main)), key=lambda m: (xs[m] - x) ** 2 + (ys[m] - y) ** 2)
        d = ((xs[q] - x) ** 2 + (ys[q] - y) ** 2) ** 0.5
        if d <= MAX_RETIE_M:
            repl[k] = (QgsPointXY(xs[q], ys[q]), d)
        else:
            print(f"PERLU CEK: waypoint #{k} berjarak {d:.1f} m dari jaringan utama; tidak dipindahkan.")
    for ow in ([True, False] if USE_ONEWAY else [False]):
        g, t = get_graph(ow)
        t = list(t)
        for k, (pt_, _d) in repl.items():
            t[k] = pt_
        _cache[ow] = (g, t)
    print(f"{len(repl)} waypoint dipindah ke jaringan utama")
    return repl

REPL = retie_ke_jaringan_utama()

# rutekan tiap pasangan waypoint: patuh satu arah dulu, kalau buntu atau muter jauh pakai dua arah
rows, laporan = [], []
for r, (s, e) in zip(routes, spans):
    wps, labels = r["wps"], r["labels"]
    status, full, putus, used_two, langgar = "gagal", [], [], False, []
    if len(wps) >= 2:
        sk = sk_names(r["jalur"])
        pts = [REPL[k][0] if k in REPL else wps[k - s] for k in range(s, e)]
        g1, t1 = graf_bobot(USE_ONEWAY, pts, sk)
        g2, t2 = graf_bobot(False, pts, sk)
        for i in range(s, e - 1):
            seg = shortest(g1, t1[i - s], t1[i - s + 1])
            if USE_ONEWAY:
                seg2 = shortest(g2, t2[i - s], t2[i - s + 1])
                if seg is None and seg2 is not None:
                    seg = seg2
                    used_two = True
                elif seg is not None and seg2 is not None:
                    l1, l2 = plen(seg), plen(seg2)
                    if l1 > DETOUR_RATIO * l2 and l1 - l2 > DETOUR_MIN_M:
                        seg = seg2
                        used_two = True
                        langgar.append("dua_arah:%s -> %s (%d m, bukan %d m)" % (labels[i - s], labels[i - s + 1], l2, l1))
            # rute gagal, ga digambar garis lurus palsu
            if seg is None:
                putus.append("putus:" + labels[i - s] + " -> " + labels[i - s + 1])
                break
            full += seg if not full else seg[1:]
        used_tied = t1
        if putus:
            detail = r["notes"] + r["loncat"] + putus + r["info"]
            rows.append((r["kode"], r["arah"], "gagal_routing", 0, 0, detail))
            laporan.append([r["kode"], r["arah"], "gagal_routing", "; ".join(detail)])
            continue
        status = "fallback_dua_arah" if used_two else "ok"
    if len(full) < 2:
        detail = r["notes"] + r["loncat"] + r["info"]
        rows.append((r["kode"], r["arah"], "gagal_waypoint", 0, 0, detail))
        laporan.append([r["kode"], r["arah"], "gagal_waypoint", "; ".join(detail)])
        continue
    # kasih status, yang ada tanda perlu dicek harus dicek manual di qgis
    max_snap = max(wps[i].distance(used_tied[i]) for i in range(e - s))
    review_flags = []
    if r["notes"]:
        status += " + sebagian"
        review_flags.append("perlu_verifikasi_token")
    if r["loncat"]:
        status += " + loncat_perlu_cek"
        review_flags.append("perlu_verifikasi_sambungan")
    retied_here = [k for k in range(s, e) if k in REPL]
    if retied_here:
        status += " + retie_perlu_cek"
        review_flags.append("waypoint_dipindahkan_ke_jaringan_utama:" + ",".join(str(k) for k in retied_here))
    if max_snap > 150:
        status += " + snap_jauh"
        review_flags.append("perlu_verifikasi_snap")
    if langgar:
        status += " + oneway_dilanggar_cek"
        review_flags.append("perlu_verifikasi_satu_arah")
    if review_flags and status.startswith(("ok", "fallback_dua_arah")):
        status += " + BELUM_VALID"
    pindah = ["pindah:%s (%d m)" % (labels[k - s], REPL[k][1]) for k in sorted(REPL) if s <= k < e]
    catatan = r["notes"] + r["loncat"] + putus + langgar + pindah + r["info"]
    geom = QgsGeometry.fromPolylineXY(full)
    nf = QgsFeature(out.fields())
    nf.setGeometry(geom)
    nf.setAttributes([r["kode"], r["nama"], r["arah"], osm_lintasan(r["jalur"]), r["jalur"],
                      round(geom.length(), 1), round(max_snap, 1), status])
    pr.addFeature(nf)
    rows.append((r["kode"], r["arah"], status, round(geom.length()), round(max_snap), catatan))
    laporan.append([r["kode"], r["arah"], status, "; ".join(catatan)])
out.updateExtents()

# simpan hasil ke geojson (wgs84) dan tampilkan di qgis
processing.run("native:reprojectlayer", {"INPUT": out, "TARGET_CRS": WGS84, "OUTPUT": OUT_PATH})
QgsProject.instance().addMapLayer(QgsVectorLayer(ROADS_PATH, "osm_jalan", "ogr"))
QgsProject.instance().addMapLayer(QgsVectorLayer(OUT_PATH, "trayek_snapped", "ogr"))

# laporan status tiap rute
with open(LAPORAN_PATH, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["kode_trayek", "arah", "status", "catatan"])
    w.writerows(laporan)

# tabel nama di pdf ke nama jalan osm
with open(NAMA_OSM_PATH, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["kode_trayek", "arah", "urutan", "nama_pdf", "jenis", "nama_osm", "sumber", "nama_gmaps"])
    for r in routes:
        for i, t in enumerate([x.strip() for x in r["jalur"].split(">")], 1):
            if t in IGNORE_TOKENS:
                w.writerow([r["kode"], r["arah"], i, t, "diabaikan_simpang", "", r["sumber"], ""])
                continue
            res = resolve(t)
            if res is None:
                w.writerow([r["kode"], r["arah"], i, t, "TIDAK_KETEMU", "", r["sumber"], ""])
            elif res["kind"] == "street":
                w.writerow([r["kode"], r["arah"], i, t, "jalan_osm", " / ".join(res["osm"]), r["sumber"], ""])
            else:
                w.writerow([r["kode"], r["arah"], i, t, "titik_geocode", "", r["sumber"], ""])
print("Pemetaan nama PDF -> OSM:", NAMA_OSM_PATH)

# ringkasan di console
print("\n=== HASIL ===")
ok = 0
for kode, arah, status, L, ms, notes in rows:
    ok += status.startswith("ok") or status.startswith("fallback")
    print(f"{kode} | {arah} | {status} | {L} m | snap max {ms} m" + (f" | {len(notes)} catatan" if notes else ""))
print(f"\n{ok}/{len(rows)} rute tersambung. Detail token yang gagal ada di: {LAPORAN_PATH}")
print("Tersimpan:", OUT_PATH)
print("PENTING: status 'BELUM_VALID' dst. hanya tebakan heuristik. Jalankan validasi_trayek_final.py untuk menilai rute.")
print("Jangan jalankan overlap/kepadatan sebelum rute yang dipakai analisis sudah divalidasi.")