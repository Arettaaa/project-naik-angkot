<?php

namespace App\Http\Controllers\Api;

use App\Http\Controllers\Controller;
use App\Services\PencariRuteDijkstra;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

// api data naik (navigasi angkot), baca langsung dari schema postgis "naik"
// semua koordinat EPSG:4326 (lon, lat), geojson dibangun di postgresql biar cepat
class TrayekController extends Controller
{
    // tarif flat paling umum di naik.tarif_rute (default 5000), buat trayek yang belum diisi tarifnya
    private const TARIF_UMUM = "SELECT COALESCE((SELECT tarif FROM naik.tarif_rute WHERE tarif IS NOT NULL
                                 GROUP BY tarif ORDER BY COUNT(*) DESC, tarif LIMIT 1), 5000) AS tarif";

    // garis tunggal dari MultiLineString (dipakai ST_LineLocatePoint)
    private const LINE = "CASE WHEN GeometryType(ST_LineMerge(g.geom)) = 'LINESTRING'
                               THEN ST_LineMerge(g.geom) ELSE ST_GeometryN(ST_LineMerge(g.geom), 1) END";

    // "08" / "8" / "Trayek 08" / "07A" jadi "Trayek 08" / "Trayek 07A"
    private function kode(string $k): string
    {
        $k = trim(urldecode($k));
        // kalau udah ada kata trayek, tinggal dirapikan
        if (stripos($k, 'trayek') === 0) {
            return 'Trayek ' . trim(substr($k, 6));
        }
        // angka doang (8, 08, 7a) dijadiin 2 digit + huruf besar
        if (preg_match('/^0*(\d+)([A-Za-z]*)$/', $k, $m)) {
            return 'Trayek ' . str_pad($m[1], 2, '0', STR_PAD_LEFT) . strtoupper($m[2]);
        }
        return $k;
    }

    private function geojson(?string $json): JsonResponse
    {
        return response()->json(json_decode($json ?? '{"type":"FeatureCollection","features":[]}'));
    }

    // gabung ruas berurutan yang namanya sama, buang potongan jalan samping yang pendek (< 40 m)
    private function urutanJalan(array $ruas): array
    {
        $grup = [];
        foreach ($ruas as $j) {
            $n = count($grup);
            if ($n && $grup[$n - 1]['nama'] === $j->nama) {
                $grup[$n - 1]['m'] += (float) $j->panjang_m;
            } else {
                $grup[] = ['nama' => $j->nama, 'm' => (float) $j->panjang_m];
            }
        }
        $out = [];
        foreach ($grup as $g) {
            if ($g['m'] < 40) {
                continue;
            }
            if (!$out || end($out) !== $g['nama']) {
                $out[] = $g['nama'];
            }
        }
        return $out;
    }

    // titik tiap jalan yang dilewati rute (urut): nama jalan + koordinat tengah jalan itu
    // logikanya sama kayak urutanJalan, cuma ditambah lat/lng
    private function titikJalan(int $ruteId): array
    {
        try {
            $rows = DB::select("
                SELECT j.nama_tampil AS nama, j.panjang_m,
                       ST_Y(ST_ClosestPoint(k.geom, ST_Centroid(k.geom))) AS lat,
                       ST_X(ST_ClosestPoint(k.geom, ST_Centroid(k.geom))) AS lng
                FROM naik.rute_ruas_jalan rr
                JOIN naik.ruas_jalan j ON j.ruas_id = rr.ruas_id
                JOIN naik.v_ruas_kepadatan k ON k.ruas_id = rr.ruas_id
                WHERE rr.rute_id = ? ORDER BY rr.urutan", [$ruteId]);

            $grup = [];
            foreach ($rows as $j) {
                $n = count($grup);
                if ($n && $grup[$n - 1]['nama'] === $j->nama) {
                    $grup[$n - 1]['m'] += (float) $j->panjang_m;
                } else {
                    $grup[] = ['nama' => $j->nama, 'm' => (float) $j->panjang_m, 'lat' => (float) $j->lat, 'lng' => (float) $j->lng];
                }
            }
            $out = [];
            foreach ($grup as $g) {
                if ($g['m'] < 40) {
                    continue;
                }
                if ($out && end($out)['nama'] === $g['nama']) {
                    continue;
                }
                $out[] = ['nama' => $g['nama'], 'lat' => $g['lat'], 'lng' => $g['lng']];
            }
            return $out;
        } catch (\Throwable $e) {
            return [];
        }
    }

    // GET /api/trayek, daftar trayek buat dropdown filter dan legenda
    public function trayek(): JsonResponse
    {
        $rows = DB::select("
            SELECT r.kode_trayek, MIN(r.nama_trayek) AS nama_trayek,
                   '#' || substr(md5(r.kode_trayek), 1, 6) AS warna,
                   json_agg(json_build_object('rute_id', r.rute_id, 'arah', r.arah,
                            'asal', r.asal, 'tujuan', r.tujuan) ORDER BY r.rute_id) AS arah,
                   COALESCE(MAX(t.tarif), (" . self::TARIF_UMUM . ")) AS tarif, MIN(s.nama_sumber) AS sumber
            FROM naik.rute r
            LEFT JOIN naik.tarif_rute t ON t.kode_trayek = r.kode_trayek
            LEFT JOIN naik.sumber_data s ON s.sumber_id = r.sumber_id
            GROUP BY r.kode_trayek
            ORDER BY r.kode_trayek");
        foreach ($rows as $r) {
            $r->arah = json_decode($r->arah);
            $r->tarif = $r->tarif !== null ? (int) $r->tarif : null;
        }
        return response()->json($rows);
    }

    // GET /api/rute?kode=08, semua rute (geojson), filter kode trayek boleh kosong
    public function rute(Request $req): JsonResponse
    {
        $kode = $req->filled('kode') ? $this->kode($req->query('kode')) : null;
        $row = DB::selectOne("
            SELECT json_build_object('type', 'FeatureCollection', 'features', COALESCE(json_agg(json_build_object(
                     'type', 'Feature',
                     'geometry', ST_AsGeoJSON(v.geom, 6)::json,
                     'properties', json_build_object(
                        'rute_id', v.rute_id, 'kode_trayek', v.kode_trayek, 'arah', v.arah,
                        'nama_trayek', v.nama_trayek, 'asal', v.asal, 'tujuan', v.tujuan,
                        'warna', v.warna, 'panjang_m', v.panjang_m, 'tarif', COALESCE(t.tarif, d.tarif))
                   ) ORDER BY v.rute_id), '[]'::json))::text AS fc
            FROM naik.v_rute_peta v
            LEFT JOIN naik.tarif_rute t ON t.kode_trayek = v.kode_trayek
            CROSS JOIN (" . self::TARIF_UMUM . ") d
            WHERE (?::text IS NULL OR v.kode_trayek = ?)", [$kode, $kode]);
        return $this->geojson($row->fc);
    }

    // GET /api/trayek/{kode}, detail satu trayek: arah, lintasan, urutan jalan, tarif
    public function detail(string $kode): JsonResponse
    {
        $input = trim(urldecode($kode));
        $kodeTrayek = $this->kode($input);

        // cari pakai beberapa variasi kode: persis input, hasil kode(), atau tanpa kata trayek
        $rute = DB::select("
            SELECT r.rute_id, r.arah, r.nama_trayek, r.asal, r.tujuan, r.lintasan,
                   g.panjang_m, s.nama_sumber AS sumber
            FROM naik.rute r
            JOIN naik.rute_geometri g ON g.rute_id = r.rute_id
            LEFT JOIN naik.sumber_data s ON s.sumber_id = r.sumber_id
            WHERE r.kode_trayek = ? 
               OR r.kode_trayek = ?
               OR LOWER(r.kode_trayek) = LOWER(?)
               OR regexp_replace(r.kode_trayek, '^Trayek\s*', '', 'i') = regexp_replace(?, '^Trayek\s*', '', 'i')
            ORDER BY r.rute_id", [$input, $kodeTrayek, $input, $input]);

        if (!$rute) {
            return response()->json(['message' => "Trayek $kode tidak ditemukan"], 404);
        }
        foreach ($rute as $r) {
            // urutan nama jalan (ruas berurutan dengan nama sama digabung)
            $jalan = DB::select("
                SELECT j.nama_tampil AS nama, j.panjang_m
                FROM naik.rute_ruas_jalan rr JOIN naik.ruas_jalan j ON j.ruas_id = rr.ruas_id
                WHERE rr.rute_id = ? ORDER BY rr.urutan", [$r->rute_id]);
            $r->urutan_jalan = $this->urutanJalan($jalan);
            $r->titik_jalan = $this->titikJalan($r->rute_id);
            $r->panjang_m = (float) $r->panjang_m;
            $r->halte = explode(' > ', $r->lintasan);
            unset($r->lintasan);
        }
        $kodeDb = $rute[0]->kode_trayek ?? $kodeTrayek;
        $tarif = DB::selectOne("SELECT tarif, keterangan FROM naik.tarif_rute WHERE kode_trayek = ? OR kode_trayek = ?", [$kodeDb, $input]);
        if (!$tarif || $tarif->tarif === null) {
            $tarif = (object) [
                'tarif' => DB::selectOne(self::TARIF_UMUM)->tarif,
                'keterangan' => $tarif->keterangan ?? 'Tarif umum angkot Kota Bogor'
            ];
        }
        return response()->json([
            'kode_trayek' => $kodeDb,
            'warna' => '#' . substr(md5($kodeDb), 0, 6),
            'tarif' => $tarif ? (int) $tarif->tarif : null,
            'keterangan_tarif' => $tarif->keterangan ?? null,
            'rute' => $rute,
        ]);
    }

    // GET /api/kepadatan?tingkat=Tinggi&bbox=minLon,minLat,maxLon,maxLat
    // ruas jalan + kelas kepadatannya (geojson)
    public function kepadatan(Request $req): JsonResponse
    {
        // filter tingkat (rendah/sedang/tinggi) dan bbox, dua-duanya boleh kosong
        $tingkat = $req->filled('tingkat') ? ucfirst(strtolower($req->query('tingkat'))) : null;
        $bbox = null;
        if ($req->filled('bbox')) {
            $b = array_map('floatval', explode(',', $req->query('bbox')));
            if (count($b) !== 4) {
                return response()->json(['message' => 'bbox harus minLon,minLat,maxLon,maxLat'], 422);
            }
            $bbox = $b;
        }
        $row = DB::selectOne(
            "
            SELECT json_build_object('type', 'FeatureCollection', 'features', COALESCE(json_agg(json_build_object(
                     'type', 'Feature',
                     'geometry', ST_AsGeoJSON(k.geom, 6)::json,
                     'properties', json_build_object(
                        'ruas_id', k.ruas_id, 'nama_jalan', k.nama_jalan, 'nama_osm', k.nama_osm,
                        'kelas_jalan', k.kelas_jalan, 'panjang_m', k.panjang_m,
                        'jumlah_trayek', k.jumlah_rute, 'tingkat', k.tingkat_kepadatan, 'trayek', k.trayek)
                   )), '[]'::json))::text AS fc
            FROM naik.v_ruas_kepadatan k
            WHERE (?::text IS NULL OR k.tingkat_kepadatan = ?)
              AND (?::float8 IS NULL OR k.geom && ST_MakeEnvelope(?, ?, ?, ?, 4326))",
            [$tingkat, $tingkat, $bbox[0] ?? null, $bbox[0] ?? null, $bbox[1] ?? null, $bbox[2] ?? null, $bbox[3] ?? null]
        );
        return $this->geojson($row->fc);
    }

    // GET /api/kepadatan/ringkasan, total km per kelas + jalan paling padat
    public function ringkasan(): JsonResponse
    {
        // total km per kelas kepadatan
        $kelas = DB::select("
            SELECT tingkat_kepadatan AS tingkat, COUNT(*) AS ruas, ROUND(SUM(panjang_m) / 1000.0, 2) AS km
            FROM naik.v_ruas_kepadatan GROUP BY 1
            ORDER BY CASE tingkat_kepadatan WHEN 'Tinggi' THEN 1 WHEN 'Sedang' THEN 2 ELSE 3 END");
        // 10 jalan paling padat (nama jalan generik dibuang)
        $top = DB::select("
            SELECT nama_jalan, MAX(jumlah_rute) AS maks_trayek,
                   ROUND(SUM(panjang_m) FILTER (WHERE jumlah_rute >= 2) / 1000.0, 2) AS km_overlap
            FROM naik.v_ruas_kepadatan
            WHERE nama_jalan NOT LIKE 'Jalan lingkungan%' AND nama_jalan NOT LIKE 'Jalan akses%'
              AND nama_jalan NOT LIKE 'Jalan lokal%' AND nama_jalan NOT LIKE 'Jalan penghubung%'
            GROUP BY nama_jalan
            HAVING MAX(jumlah_rute) >= 2 AND COALESCE(SUM(panjang_m) FILTER (WHERE jumlah_rute >= 2), 0) >= 100
            ORDER BY maks_trayek DESC, km_overlap DESC LIMIT 10");
        return response()->json(['kelas' => $kelas, 'jalan_terpadat' => $top]);
    }

    // siapin garis rute (UTM 48S, meter) + posisi titik transfer di tiap rute, dalam bentuk materialized view
    // dibuat sekali, kalau jumlah rute / titik transfer berubah view di-refresh otomatis
    // view ikut kehapus kalau buat_skema_rute_v4.py bangun ulang tabel, nanti dibuat lagi di request berikutnya
    private function siapkanGarisRute(): void
    {
        $line = self::LINE;
        $ada = DB::selectOne("SELECT to_regclass('naik.mv_rute_garis') IS NOT NULL AS g,
                                     to_regclass('naik.mv_transfer_rute') IS NOT NULL AS t");
        try {
            if ($ada->g) {
                // versi lama view (masih menyimpan arah) atau isinya beda dari tabel -> bangun ulang
                $cek = DB::selectOne("SELECT
                    EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'naik.mv_rute_garis'::regclass
                            AND attname = 'arah' AND NOT attisdropped) AS lama,
                    (SELECT COUNT(*) FROM naik.mv_rute_garis) <> (SELECT COUNT(*) FROM naik.rute_geometri) AS beda_g,
                    " . ($ada->t ? "(SELECT COUNT(DISTINCT transfer_id) FROM naik.mv_transfer_rute)
                        <> (SELECT COUNT(*) FROM naik.titik_transfer)" : 'false') . " AS beda_t");
                if ($cek->lama) {
                    DB::statement('DROP MATERIALIZED VIEW IF EXISTS naik.mv_rute_garis CASCADE');
                    $ada->g = $ada->t = false;
                } elseif ($cek->beda_g) {
                    DB::statement('REFRESH MATERIALIZED VIEW naik.mv_rute_garis');
                    if ($ada->t) {
                        DB::statement('REFRESH MATERIALIZED VIEW naik.mv_transfer_rute');
                    }
                } elseif ($cek->beda_t) {
                    DB::statement('REFRESH MATERIALIZED VIEW naik.mv_transfer_rute');
                }
            }
            if (!$ada->g) {
                DB::statement("CREATE MATERIALIZED VIEW IF NOT EXISTS naik.mv_rute_garis AS
                    SELECT ru.rute_id, ru.kode_trayek,
                           ST_Transform($line, 32748) AS g,
                           ST_Length(ST_Transform($line, 32748)) AS len
                    FROM naik.rute ru JOIN naik.rute_geometri g ON g.rute_id = ru.rute_id");
                DB::statement("CREATE INDEX IF NOT EXISTS idx_mv_rute_garis_g ON naik.mv_rute_garis USING GIST (g)");
                DB::statement("CREATE INDEX IF NOT EXISTS idx_mv_rute_garis_id ON naik.mv_rute_garis (rute_id)");
            }
            if (!$ada->t) {
                DB::statement("CREATE MATERIALIZED VIEW IF NOT EXISTS naik.mv_transfer_rute AS
                    SELECT tt.transfer_id, r.rute_id, r.kode_trayek,
                           ST_LineLocatePoint(r.g, ST_Transform(tt.geom, 32748)) AS f,
                           ST_Distance(r.g, ST_Transform(tt.geom, 32748)) AS d
                    FROM naik.titik_transfer tt
                    JOIN naik.mv_rute_garis r ON r.kode_trayek IN (tt.trayek_a, tt.trayek_b)");
                DB::statement("CREATE INDEX IF NOT EXISTS idx_mv_transfer_rute_rute ON naik.mv_transfer_rute (rute_id, f)");
                DB::statement("CREATE INDEX IF NOT EXISTS idx_mv_transfer_rute_tt ON naik.mv_transfer_rute (transfer_id)");
            }
        } catch (\Throwable $e) {
            // dua request bersamaan membuat view yang sama -> yang kalah cukup memakai hasil yang menang
            if (!str_contains($e->getMessage(), 'already exists')) {
                throw $e;
            }
        }
    }

    // GET /api/rekomendasi?asal=-6.59,106.79&tujuan=-6.57,106.81[&radius=800]
    // rekomendasi rute pakai dijkstra + yen di graf trayek (lihat PencariRuteDijkstra), maksimal 3 angkot
    // radius = jarak jalan kaki maksimal ke jalur, default 800 m
    // ?metode=lama pakai pencarian lama (langsung + 1x pindah) sebagai pembanding
    public function rekomendasi(Request $req): JsonResponse
    {
        if ($req->query('metode') === 'lama') {
            return $this->rekomendasiLama($req);
        }
        // ubah "lat,lon" jadi [lat, lon], null kalau formatnya salah
        $parse = function (?string $s) {
            $p = array_map('trim', explode(',', (string) $s));
            return (count($p) === 2 && is_numeric($p[0]) && is_numeric($p[1])) ? [(float) $p[0], (float) $p[1]] : null;
        };
        $a = $parse($req->query('asal'));
        $b = $parse($req->query('tujuan'));
        if (!$a || !$b) {
            return response()->json(['message' => 'Format: asal=lat,lon&tujuan=lat,lon'], 422);
        }
        // radius jalan kaki: default 800 m, dibatasi 100 sampai 1500
        $rad = min(max((float) $req->query('radius', 800), 100), 1500);
        $this->siapkanGarisRute();
        $t0 = microtime(true);

        // bikin graf (titik transfer + asal + tujuan), terus cari rutenya
        $g = new PencariRuteDijkstra($a, $b, $rad);
        $g->bangun();
        // yen dua tahap: alternatif sampai 2 angkot dulu, lalu yang 3 angkot (supaya opsi 2 angkot yang
        // lebih murah tidak tergeser oleh rute 3 angkot yang hanya sedikit lebih cepat)
        $g->maksAngkot = 2;
        $hasilYen = $g->yen(12);
        $g->maksAngkot = 3;
        foreach ($g->yen(10) as $p) {
            if (count($p['sisi']) === 3) {
                $hasilYen[] = $p;
            }
        }
        // satu dijkstra lagi dengan bobot waktu asli: opsi paling cepat walau jalan kakinya jauh
        $g->bobot = 'menit';
        $cepat = $g->dijkstra('O');
        $g->bobot = 'w';
        if ($cepat) {
            $hasilYen[] = ['biaya' => array_sum(array_map(fn($id) => $g->sisi($id)['w'], $cepat[1])), 'sisi' => $cepat[1]];
        }
        // urutin dari biaya paling kecil
        usort($hasilYen, fn($x, $y) => $x['biaya'] <=> $y['biaya']);

        // waktu angkot langsung per rute: rute pindah yang angkot terakhirnya rute ini hanya dipakai kalau
        // memang lebih cepat (mis. naik angkot lain dulu supaya jalan kaki ke rute itu lebih dekat)
        $ruteLangsung = [];
        foreach ($hasilYen as $p) {
            if (count($p['sisi']) === 1) {
                $ruteLangsung[$g->sisi($p['sisi'][0])['rute']] = $p['biaya'];
            }
        }
        $opsi = [];
        $urutanKode = [];
        foreach ($hasilYen as $p) {
            $leg = array_map(fn($id) => $g->sisi($id), $p['sisi']);
            $kode = array_column($leg, 'kode');
            $kunci = implode('>', $kode);
            if (isset($urutanKode[$kunci]) || count(array_unique($kode)) < count($kode)) {
                continue;   // kombinasi trayek sama / trayek dipakai dua kali
            }
            if (count($leg) > 1 && isset($ruteLangsung[end($leg)['rute']]) && $p['biaya'] > $ruteLangsung[end($leg)['rute']] - 1) {
                continue;
            }
            $urutanKode[$kunci] = true;
            $opsi[] = ['skor' => $p['biaya'], 'menit' => array_sum(array_column($leg, 'menit')), 'leg' => $leg];
        }

        // pilih yang ditampilkan: pindah hanya kalau waktunya bersaing
        $grup = [1 => [], 2 => [], 3 => []];
        foreach ($opsi as $o) {
            $grup[count($o['leg'])][] = $o;
        }
        $terbaik = fn($n) => $grup[$n] ? min(array_column($grup[$n], 'skor')) : INF;
        $b1 = $terbaik(1);
        $b2 = $terbaik(2);
        $grup[1] = array_slice($grup[1], 0, 5);
        // jalan kaki total sebuah opsi; kalau angkot langsung terbaik menyuruh jalan jauh (>= 600 m), opsi pindah
        // yang jalan kakinya jauh lebih sedikit tetap ditampilkan walau lebih lama
        $jalan = fn($o) => array_sum(array_map(fn($e) => $e['d1'] + $e['d2'], $o['leg']));
        $jalanB1 = $grup[1] ? $jalan(array_reduce($grup[1], fn($c, $o) => $c === null || $o['skor'] < $c['skor'] ? $o : $c)) : 0;
        $grup[2] = array_slice(array_values(array_filter(
            $grup[2],
            fn($o) => $o['skor'] <= $b1 + 10 || ($jalanB1 >= 600 && $jalan($o) <= 0.6 * $jalanB1)
        )), 0, 5);
        $grup[3] = array_slice(array_values(array_filter(
            $grup[3],
            fn($o) => (!$grup[1] && !$grup[2]) || $o['skor'] <= min($b1, $b2) - 5
        )), 0, 3);
        // opsi paling cepat (menit asli) selalu ikut tampil walau jalan kakinya jauh, biar pengguna bisa memilih
        if ($opsi) {
            $cepat = array_reduce($opsi, fn($c, $o) => $c === null || $o['menit'] < $c['menit'] ? $o : $c);
            $n = count($cepat['leg']);
            if (!in_array($cepat, $grup[$n], true)) {
                $grup[$n][] = $cepat;
                usort($grup[$n], fn($x, $y) => $x['skor'] <=> $y['skor']);
            }
        }

        // geometri potongan jalur tiap angkot + titik pindah (sekali query)
        $nilai = [];
        $param = [];
        $titikId = [];
        foreach ($grup as $n => $os) {
            foreach ($os as $i => $o) {
                foreach ($o['leg'] as $j => $e) {
                    $nilai[] = '(?::text, ?::int, ?::float8, ?::float8)';
                    array_push($param, "$n-$i-$j", $e['rute'], $e['f1'], $e['f2']);
                    if ($e['v'] !== 'D') {
                        $titikId[] = (int) substr($e['v'], 1);
                    }
                }
            }
        }
        $geom = [];
        if ($nilai) {
            foreach (
                DB::select("SELECT v.k, ST_AsGeoJSON(ST_Transform(ST_LineSubstring(r.g, v.f1, v.f2), 4326), 6) AS gj
                                 FROM (VALUES " . implode(',', $nilai) . ") v(k, rid, f1, f2)
                                 JOIN naik.mv_rute_garis r ON r.rute_id = v.rid", $param) as $x
            ) {
                $geom[$x->k] = json_decode($x->gj);
            }
        }
        $titik = [];
        if ($titikId) {
            $in = implode(',', array_fill(0, count($titikId), '?'));
            foreach (DB::select("SELECT transfer_id, ST_AsGeoJSON(geom, 6) AS gj FROM naik.titik_transfer WHERE transfer_id IN ($in)", $titikId) as $x) {
                $titik['t' . $x->transfer_id] = json_decode($x->gj);
            }
        }
        // tarif tiap trayek, yang kosong pakai tarif umum
        $tarifUmum = (int) DB::selectOne(self::TARIF_UMUM)->tarif;
        $tarif = [];
        foreach (DB::select('SELECT kode_trayek, tarif FROM naik.tarif_rute') as $x) {
            $tarif[$x->kode_trayek] = $x->tarif !== null ? (int) $x->tarif : $tarifUmum;
        }

        // susun hasil buat frontend, dikelompokkan 1 / 2 / 3 angkot
        $keluaran = [1 => [], 2 => [], 3 => []];
        foreach ($grup as $n => $os) {
            foreach ($os as $i => $o) {
                $leg = $o['leg'];
                $legs = [];
                $pindah = [];
                foreach ($leg as $j => $e) {
                    [$kode, $arah, $nama] = $g->infoRute($e['rute']);
                    $legs[] = [
                        'kode_trayek' => $kode,
                        'rute_id' => $e['rute'],
                        'arah' => $arah,
                        'nama_trayek' => $nama,
                        'jarak_m' => (int) round($e['naik']),
                        'segmen' => $geom["$n-$i-$j"] ?? null
                    ];
                    if ($j < count($leg) - 1) {
                        $pindah[] = ['titik' => $titik[$e['v']] ?? null, 'jalan_m' => (int) round($e['d2'] + $leg[$j + 1]['d1'])];
                    }
                }
                $x = [
                    'menit' => (int) round($o['menit']),
                    'skor' => round($o['skor'], 1),   // bobot dijkstra (jalan kaki x2), dipakai buat urutan
                    'jalan_ke_naik_m' => (int) round($leg[0]['d1']),
                    'jalan_dari_turun_m' => (int) round(end($leg)['d2']),
                    'tarif' => array_sum(array_map(fn($l) => $tarif[$l['kode_trayek']] ?? $tarifUmum, $legs)),
                    'legs' => $legs,
                    'pindah' => $pindah,
                ];
                // field lama (dipakai tampilan sebelumnya) tetap ada untuk 1 & 2 angkot
                if ($n === 1) {
                    $x += [
                        'rute_id' => $legs[0]['rute_id'],
                        'kode_trayek' => $legs[0]['kode_trayek'],
                        'arah' => $legs[0]['arah'],
                        'nama_trayek' => $legs[0]['nama_trayek'],
                        'jarak_angkot_m' => $legs[0]['jarak_m'],
                        'segmen' => $legs[0]['segmen']
                    ];
                } else {
                    $x['jalan_pindah_m'] = array_sum(array_column($pindah, 'jalan_m'));
                }
                if ($n === 2) {
                    $x += [
                        'kode_1' => $legs[0]['kode_trayek'],
                        'arah_1' => $legs[0]['arah'],
                        'kode_2' => $legs[1]['kode_trayek'],
                        'arah_2' => $legs[1]['arah'],
                        'jarak_angkot_1_m' => $legs[0]['jarak_m'],
                        'jarak_angkot_2_m' => $legs[1]['jarak_m'],
                        'titik_transfer' => $pindah[0]['titik'],
                        'segmen_1' => $legs[0]['segmen'],
                        'segmen_2' => $legs[1]['segmen']
                    ];
                }
                $keluaran[$n][] = $x;
            }
        }

        // jarak garis lurus asal ke tujuan (meter)
        $lurus = DB::selectOne(
            "SELECT ROUND(ST_Distance(ST_SetSRID(ST_MakePoint(?, ?), 4326)::geography,
                                                         ST_SetSRID(ST_MakePoint(?, ?), 4326)::geography)) AS m",
            [$a[1], $a[0], $b[1], $b[0]]
        );

        return response()->json([
            'asal' => ['lat' => $a[0], 'lon' => $a[1]],
            'tujuan' => ['lat' => $b[0], 'lon' => $b[1]],
            'radius_jalan_kaki_m' => $rad,
            'jarak_lurus_m' => (int) $lurus->m,
            'langsung' => $keluaran[1],
            'transfer' => $keluaran[2],
            'transfer2' => $keluaran[3],
            'metode' => [
                'nama' => 'Dijkstra + Yen pada graf trayek',
                'sisi_graf' => $g->jumlahSisi(),
                'jumlah_dijkstra' => $g->jumlahDijkstra,
                'waktu_ms' => (int) round((microtime(true) - $t0) * 1000),
            ],
            'catatan' => 'Urut dari perkiraan waktu: jalan kaki 4,5 km/jam, angkot 15 km/jam, tunggu 5 menit per angkot. Tarif flat per angkot.',
        ]);
    }

    // pencarian lama: langsung + 1x pindah pakai sql, cuma buat pembanding (?metode=lama)
    private function rekomendasiLama(Request $req): JsonResponse
    {
        // ubah "lat,lon" jadi [lat, lon], null kalau formatnya salah
        $parse = function (?string $s) {
            $p = array_map('trim', explode(',', (string) $s));
            return (count($p) === 2 && is_numeric($p[0]) && is_numeric($p[1])) ? [(float) $p[0], (float) $p[1]] : null;
        };
        $a = $parse($req->query('asal'));
        $b = $parse($req->query('tujuan'));
        if (!$a || !$b) {
            return response()->json(['message' => 'Format: asal=lat,lon&tujuan=lat,lon'], 422);
        }
        $rad = min(max((float) $req->query('radius', 800), 100), 1500);   // jarak jalan kaki maks ke jalur (m)
        $this->siapkanGarisRute();

        // perkiraan waktu (menit): jalan kaki 75 m/mnt (4,5 km/jam), angkot 250 m/mnt (15 km/jam), tunggu 5 mnt/angkot
        $JALAN = 75.0;
        $ANGKOT = 250.0;
        $TUNGGU = 5.0;
        $PINDAH = 250.0;   // jarak maks titik pindah ke jalur tiap angkot (m), jadi jalan kaki pindah <= ±500 m
        $params = [$a[1], $a[0], $b[1], $b[0], $rad];
        $base = "
            p AS (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(?, ?), 4326), 32748) AS a,
                         ST_Transform(ST_SetSRID(ST_MakePoint(?, ?), 4326), 32748) AS b, ?::float8 AS rad),
            ra AS (SELECT r.rute_id, r.kode_trayek, ru.arah, ru.nama_trayek, r.g, r.len,
                          ST_LineLocatePoint(r.g, p.a) AS pa, ST_Distance(r.g, p.a) AS da
                   FROM naik.mv_rute_garis r JOIN naik.rute ru ON ru.rute_id = r.rute_id, p
                   WHERE ST_DWithin(r.g, p.a, p.rad)),
            rb AS (SELECT r.rute_id, r.kode_trayek, ru.arah, r.g, r.len,
                          ST_LineLocatePoint(r.g, p.b) AS pb, ST_Distance(r.g, p.b) AS db
                   FROM naik.mv_rute_garis r JOIN naik.rute ru ON ru.rute_id = r.rute_id, p
                   WHERE ST_DWithin(r.g, p.b, p.rad))";

        // ---- 1 angkot: satu pilihan terbaik per trayek ----
        $langsung = DB::select("
            WITH $base,
            c AS (
              SELECT ra.rute_id, ra.kode_trayek, ra.arah, ra.nama_trayek, ra.g, ra.pa, rb.pb, ra.da, rb.db,
                     (rb.pb - ra.pa) * ra.len AS len,
                     (ra.da + rb.db) / $JALAN + (rb.pb - ra.pa) * ra.len / $ANGKOT + $TUNGGU AS menit
              FROM ra JOIN rb ON rb.rute_id = ra.rute_id AND ra.pa < rb.pb
            ), best AS (
              SELECT DISTINCT ON (kode_trayek) * FROM c ORDER BY kode_trayek, menit
            )
            SELECT best.rute_id, best.kode_trayek, best.arah, best.nama_trayek,
                   ROUND(da) AS jalan_ke_naik_m, ROUND(db) AS jalan_dari_turun_m, ROUND(len) AS jarak_angkot_m,
                   ROUND(menit) AS menit,
                   ST_AsGeoJSON(ST_Transform(ST_LineSubstring(g, pa, pb), 4326), 6) AS segmen,
                   COALESCE(t.tarif, d.tarif) AS tarif
            FROM best LEFT JOIN naik.tarif_rute t ON t.kode_trayek = best.kode_trayek
            CROSS JOIN (" . self::TARIF_UMUM . ") d
            ORDER BY best.menit
            LIMIT 5", $params);

        // ---- 2 angkot: pindah di titik_transfer (posisinya di tiap rute sudah dihitung di mv_transfer_rute) ----
        $transfer = DB::select("
            WITH $base,
            ta AS (   -- titik pindah yang dilewati SETELAH naik di rute pertama
              SELECT ra.*, x.transfer_id, x.f AS fa, x.d AS dxa
              FROM ra JOIN naik.mv_transfer_rute x ON x.rute_id = ra.rute_id AND x.f > ra.pa
                                               AND x.d <= $PINDAH   -- titik pindah harus dekat jalur ini
              WHERE NOT EXISTS (SELECT 1 FROM rb WHERE rb.rute_id = ra.rute_id AND rb.pb > ra.pa)  -- 1 angkot cukup
            ), tb AS ( -- titik pindah yang dilewati SEBELUM turun di rute kedua
              SELECT rb.*, y.transfer_id, y.f AS fb, y.d AS dyb
              FROM rb JOIN naik.mv_transfer_rute y ON y.rute_id = rb.rute_id AND y.f < rb.pb AND y.d <= $PINDAH
            ), c AS (
              SELECT ta.kode_trayek AS ka, ta.arah AS arah_1, ta.g AS ga, ta.pa, ta.fa, ta.da,
                     tb.kode_trayek AS kb, tb.arah AS arah_2, tb.g AS gb, tb.fb, tb.pb, tb.db,
                     ta.transfer_id, ta.dxa + tb.dyb AS dt,
                     (ta.fa - ta.pa) * ta.len AS len_a, (tb.pb - tb.fb) * tb.len AS len_b
              FROM ta JOIN tb ON tb.transfer_id = ta.transfer_id AND tb.kode_trayek <> ta.kode_trayek
            ), s AS (
              SELECT *, (da + db + dt) / $JALAN + (len_a + len_b) / $ANGKOT + 2 * $TUNGGU AS menit
              FROM c WHERE len_a >= 300 AND len_b >= 300   -- naik angkot < 300 m mending jalan kaki
            ), best AS (
              SELECT DISTINCT ON (ka, kb) * FROM s ORDER BY ka, kb, menit
            )
            SELECT ka AS kode_1, arah_1, kb AS kode_2, arah_2,
                   ROUND(da) AS jalan_ke_naik_m, ROUND(db) AS jalan_dari_turun_m, ROUND(dt) AS jalan_pindah_m,
                   ROUND(len_a) AS jarak_angkot_1_m, ROUND(len_b) AS jarak_angkot_2_m, ROUND(menit) AS menit,
                   ST_AsGeoJSON(tt.geom, 6) AS titik_transfer,
                   ST_AsGeoJSON(ST_Transform(ST_LineSubstring(ga, pa, fa), 4326), 6) AS segmen_1,
                   ST_AsGeoJSON(ST_Transform(ST_LineSubstring(gb, fb, pb), 4326), 6) AS segmen_2,
                   COALESCE(t1.tarif, d.tarif) + COALESCE(t2.tarif, d.tarif) AS tarif
            FROM best
            JOIN naik.titik_transfer tt ON tt.transfer_id = best.transfer_id
            CROSS JOIN (" . self::TARIF_UMUM . ") d
            LEFT JOIN naik.tarif_rute t1 ON t1.kode_trayek = ka
            LEFT JOIN naik.tarif_rute t2 ON t2.kode_trayek = kb
            ORDER BY menit
            LIMIT 5", $params);

        foreach (array_merge($langsung, $transfer) as $o) {
            foreach (['segmen', 'segmen_1', 'segmen_2', 'titik_transfer'] as $f) {
                if (isset($o->$f)) {
                    $o->$f = json_decode($o->$f);
                }
            }
            $o->tarif = $o->tarif !== null ? (int) $o->tarif : null;
            foreach (
                [
                    'jalan_ke_naik_m',
                    'jalan_dari_turun_m',
                    'jalan_pindah_m',
                    'jarak_angkot_m',
                    'jarak_angkot_1_m',
                    'jarak_angkot_2_m',
                    'menit'
                ] as $f
            ) {
                if (isset($o->$f)) {
                    $o->$f = (int) $o->$f;
                }
            }
        }

        // kalau sudah ada angkot langsung, opsi pindah hanya ditampilkan bila waktunya bersaing (selisih <= 5 menit)
        if ($langsung) {
            $tercepat = min(array_map(fn($o) => $o->menit, $langsung));
            $transfer = array_values(array_filter($transfer, fn($o) => $o->menit <= $tercepat + 5));
        }

        // jarak garis lurus asal ke tujuan (meter)
        $lurus = DB::selectOne(
            "SELECT ROUND(ST_Distance(ST_SetSRID(ST_MakePoint(?, ?), 4326)::geography,
                                                         ST_SetSRID(ST_MakePoint(?, ?), 4326)::geography)) AS m",
            [$a[1], $a[0], $b[1], $b[0]]
        );

        return response()->json([
            'asal' => ['lat' => $a[0], 'lon' => $a[1]],
            'tujuan' => ['lat' => $b[0], 'lon' => $b[1]],
            'radius_jalan_kaki_m' => $rad,
            'jarak_lurus_m' => (int) $lurus->m,
            'langsung' => $langsung,
            'transfer' => $transfer,
            'catatan' => 'Urut dari perkiraan waktu: jalan kaki 4,5 km/jam, angkot 15 km/jam, tunggu 5 menit per angkot. Tarif flat per angkot.',
        ]);
    }
}
