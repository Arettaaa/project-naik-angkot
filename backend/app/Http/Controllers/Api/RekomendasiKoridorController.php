<?php

namespace App\Http\Controllers\Api;

use App\Http\Controllers\Controller;
use App\Services\RekomendasiSpasialService;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Validator;

class RekomendasiKoridorController extends Controller
{
    // kategori poi yang boleh dipakai buat filter
    private const ALLOWED_KATEGORI = [
        'kuliner',
        'wisata',
        'belanja',
        'pendidikan',
        'kesehatan',
        'transportasi',
    ];

    public function __construct(
        protected RekomendasiSpasialService $spasialService
    ) {}

    // GET /api/rekomendasi/koridor/{kode}?radius=300&kategori=kuliner&limit=30
    public function index(Request $request, string $kode): JsonResponse
    {
        // cari trayeknya
        $trayek = $this->spasialService->findTrayek($kode);

        if (!$trayek) {
            $formatted = $this->spasialService->formatKodeTrayek($kode);

            return response()->json([
                'message' => "Trayek {$formatted} tidak ditemukan",
            ], 404);
        }

        // radius 50 sampai 1000 m, limit 1 sampai 100, semuanya boleh kosong
        $validator = Validator::make($request->query(), [
            'radius' => 'nullable|integer|min:50|max:1000',
            'limit' => 'nullable|integer|min:1|max:100',
            'kategori' => 'nullable|string|in:' . implode(',', self::ALLOWED_KATEGORI),
            'rute_id' => 'nullable|integer|min:1',
        ]);

        if ($validator->fails()) {
            return response()->json([
                'message' => 'Parameter permintaan tidak valid',
                'errors' => $validator->errors(),
            ], 422);
        }

        // kalau ga dikirim: radius 300 m, limit 30
        $radius = (int) $request->query('radius', 300);
        $limit = (int) $request->query('limit', 30);
        $kategori = $request->query('kategori');
        $ruteId = $request->query('rute_id') !== null ? (int) $request->query('rute_id') : null;

        // query spasialnya ada di service, controller cuma nerusin parameter
        $poi = $this->spasialService->getKoridorPoi(
            $trayek->kode_trayek,
            $radius,
            $kategori,
            $limit,
            $ruteId
        );

        return response()->json([
            'kode_trayek' => $trayek->kode_trayek,
            'nama_trayek' => $trayek->nama_trayek,
            'radius_buffer_m' => $radius,
            'filter_kategori' => $kategori,
            'total_poi' => count($poi),
            'poi' => $poi,
        ]);
    }
}