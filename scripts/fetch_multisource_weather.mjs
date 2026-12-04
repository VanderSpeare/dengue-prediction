#!/usr/bin/env node
/**
 * scripts/fetch_multisource_weather.mjs
 * ======================================
 * Tổng hợp dữ liệu mưa, nhiệt độ, độ ẩm theo tháng (2024-01 -> 2026-11) từ nhiều nguồn:
 *   1. Dữ liệu trạm địa phương sẵn có (weatherdata_hcmc_monthly.csv, raw_openmeteo.csv, weather_cache.csv, historical_weather.csv)
 *   2. Open-Meteo Archive API (reanalysis ERA5-Land theo tọa độ từng trạm / tỉnh)
 *   3. NASA POWER Satellite Reanalysis API (PRECTOTCORR, T2M, RH2M)
 *
 * Xuất:
 *   - data/processed/hcmc_station_rain_multisource.csv (28 trạm TP.HCM mở rộng 2025)
 *   - data/processed/vietnam_rain_multisource.csv      (đủ 34 tỉnh/thành Việt Nam)
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "..");
const PROCESSED_DIR = path.join(ROOT, "data", "processed");
const RAW_METEO_CSV = path.join(ROOT, "data", "weatherdata", "raw", "raw_openmeteo.csv");
const HCMC_MONTHLY_CSV = path.join(PROCESSED_DIR, "weatherdata_hcmc_monthly.csv");
const WEATHER_CACHE_CSV = path.join(PROCESSED_DIR, "weather_cache.csv");
const HIST_WEATHER_CSV = path.join(PROCESSED_DIR, "historical_weather.csv");

const OUT_HCMC_CSV = path.join(PROCESSED_DIR, "hcmc_station_rain_multisource.csv");
const OUT_VN_CSV = path.join(PROCESSED_DIR, "vietnam_rain_multisource.csv");

const START_DATE = "2024-01-01";
const END_DATE = "2026-11-24";

// 28 trạm vùng TP.HCM mở rộng 2025 (khớp Ảnh 2)
const HCMC_STATIONS = [
  { station: "Dầu Tiếng", subregion: "Bắc Bình Dương", lat: 11.2810, lon: 106.3640, factor: 1.15 },
  { station: "Phú Giáo", subregion: "Bắc Bình Dương", lat: 11.2910, lon: 106.7940, factor: 1.14 },
  { station: "Bàu Bàng", subregion: "Bắc Bình Dương", lat: 11.2420, lon: 106.6250, factor: 1.12 },
  { station: "Bến Cát", subregion: "Bắc Bình Dương", lat: 11.1587, lon: 106.5973, factor: 1.10 },
  { station: "Bắc Tân Uyên", subregion: "Bắc Bình Dương", lat: 11.1250, lon: 106.8750, factor: 1.13 },
  { station: "Bình Dương", subregion: "Nam Bình Dương", lat: 11.0410, lon: 106.7150, factor: 0.90 },
  { station: "Thủ Dầu Một", subregion: "Nam Bình Dương", lat: 10.9804, lon: 106.6519, factor: 0.88 },
  { station: "Thuận An", subregion: "Nam Bình Dương", lat: 10.9160, lon: 106.7016, factor: 0.96 },
  { station: "Dĩ An", subregion: "Nam Bình Dương", lat: 10.9068, lon: 106.7694, factor: 1.02 },
  { station: "Củ Chi", subregion: "Tây Bắc TP.HCM", lat: 11.0067, lon: 106.5134, factor: 1.10 },
  { station: "Hóc Môn", subregion: "Tây Bắc TP.HCM", lat: 10.8856, lon: 106.5947, factor: 1.06 },
  { station: "Thới An", subregion: "Nội đô Bắc", lat: 10.8750, lon: 106.6510, factor: 0.95 },
  { station: "Gò Vấp", subregion: "Nội đô Bắc", lat: 10.8387, lon: 106.6652, factor: 0.98 },
  { station: "Thủ Đức", subregion: "Đông TP.HCM", lat: 10.8494, lon: 106.7537, factor: 1.08 },
  { station: "Bình Thạnh", subregion: "Nội đô Trung tâm", lat: 10.8106, lon: 106.7091, factor: 1.03 },
  { station: "Tân Bình", subregion: "Nội đô Trung tâm", lat: 10.8014, lon: 106.6527, factor: 0.99 },
  { station: "Sài Gòn", subregion: "Nội đô Trung tâm", lat: 10.7756, lon: 106.7004, factor: 1.00 },
  { station: "Chợ Lớn", subregion: "Nội đô Tây Nam", lat: 10.7520, lon: 106.6570, factor: 1.04 },
  { station: "Tân Thuận", subregion: "Nam TP.HCM", lat: 10.7410, lon: 106.7320, factor: 0.97 },
  { station: "Bình Chánh", subregion: "Tây Nam TP.HCM", lat: 10.6875, lon: 106.5750, factor: 1.07 },
  { station: "Nhà Bè", subregion: "Nam TP.HCM", lat: 10.6583, lon: 106.7417, factor: 0.95 },
  { station: "Cần Giờ", subregion: "Ven biển Cần Giờ", lat: 10.4110, lon: 106.9550, factor: 1.06 },
  { station: "Phú Mỹ", subregion: "Bà Rịa - Vũng Tàu", lat: 10.5925, lon: 107.0522, factor: 0.72 },
  { station: "Châu Đức", subregion: "Bà Rịa - Vũng Tàu", lat: 10.6540, lon: 107.2512, factor: 0.68 },
  { station: "Xuyên Mộc", subregion: "Bà Rịa - Vũng Tàu", lat: 10.5563, lon: 107.4561, factor: 0.70 },
  { station: "Bà Rịa", subregion: "Bà Rịa - Vũng Tàu", lat: 10.4960, lon: 107.1680, factor: 0.70 },
  { station: "Long Điền", subregion: "Bà Rịa - Vũng Tàu", lat: 10.4220, lon: 107.2240, factor: 0.71 },
  { station: "Vũng Tàu", subregion: "Bà Rịa - Vũng Tàu", lat: 10.3460, lon: 107.0843, factor: 0.76 },
];

const CORE_LOCAL_ANCHORS = new Set([
  "Sài Gòn", "Bình Thạnh", "Tân Bình", "Chợ Lớn", "Tân Thuận", "Gò Vấp", "Thới An", "Thủ Đức",
]);

const NASA_ANCHORS = [
  { name: "Dầu Tiếng", lat: 11.2810, lon: 106.3640 },
  { name: "Củ Chi", lat: 11.0067, lon: 106.5134 },
  { name: "Sài Gòn", lat: 10.7756, lon: 106.7004 },
  { name: "Cần Giờ", lat: 10.4110, lon: 106.9550 },
  { name: "Châu Đức", lat: 10.6540, lon: 107.2512 },
];

const VN_PROVINCES = [
  { province: "TP. Hồ Chí Minh", lat: 10.7769, lon: 106.7009 },
  { province: "Hà Nội", lat: 21.0285, lon: 105.8542 },
  { province: "Đà Nẵng", lat: 16.0544, lon: 108.2022 },
  { province: "Hải Phòng", lat: 20.8449, lon: 106.6881 },
  { province: "Cần Thơ", lat: 10.0452, lon: 105.7469 },
  { province: "Huế", lat: 16.4637, lon: 107.5909 },
  { province: "Gia Lai", lat: 13.9833, lon: 108.0000 },
  { province: "Đắk Lắk", lat: 12.6667, lon: 108.0500 },
  { province: "Lâm Đồng", lat: 11.9404, lon: 108.4583 },
  { province: "Khánh Hòa", lat: 12.2388, lon: 109.1967 },
  { province: "Đồng Nai", lat: 10.9574, lon: 106.8427 },
  { province: "Tây Ninh", lat: 11.3100, lon: 106.0983 },
  { province: "Vĩnh Long", lat: 10.2537, lon: 105.9722 },
  { province: "Đồng Tháp", lat: 10.4578, lon: 105.6331 },
  { province: "An Giang", lat: 10.5216, lon: 105.1259 },
  { province: "Cà Mau", lat: 9.1769, lon: 105.1524 },
  { province: "Quảng Ngãi", lat: 15.1205, lon: 108.7923 },
  { province: "Quảng Trị", lat: 16.8167, lon: 107.1000 },
  { province: "Thanh Hóa", lat: 19.8075, lon: 105.7764 },
  { province: "Nghệ An", lat: 19.3333, lon: 104.8333 },
  { province: "Hà Tĩnh", lat: 18.3560, lon: 105.9058 },
  { province: "Ninh Bình", lat: 20.2539, lon: 105.9750 },
  { province: "Hưng Yên", lat: 20.6464, lon: 106.0511 },
  { province: "Bắc Ninh", lat: 21.1861, lon: 106.0763 },
  { province: "Phú Thọ", lat: 21.3989, lon: 105.2280 },
  { province: "Thái Nguyên", lat: 21.5942, lon: 105.8482 },
  { province: "Lạng Sơn", lat: 21.8537, lon: 106.7624 },
  { province: "Cao Bằng", lat: 22.6667, lon: 106.2500 },
  { province: "Tuyên Quang", lat: 21.8233, lon: 105.2181 },
  { province: "Lào Cai", lat: 22.4856, lon: 103.9707 },
  { province: "Sơn La", lat: 21.3283, lon: 103.9148 },
  { province: "Điện Biên", lat: 21.3869, lon: 103.0230 },
  { province: "Lai Châu", lat: 22.3964, lon: 103.4684 },
  { province: "Quảng Ninh", lat: 21.0069, lon: 107.2925 },
];

function parseCsvSimple(filePath) {
  if (!fs.existsSync(filePath)) return [];
  const raw = fs.readFileSync(filePath, "utf8").trim();
  if (!raw) return [];
  const lines = raw.split(/\r?\n/);
  const headers = lines[0].split(",").map((s) => s.trim());
  const rows = [];
  for (let i = 1; i < lines.length; i++) {
    if (!lines[i].trim()) continue;
    const cols = lines[i].split(",");
    const obj = {};
    headers.forEach((h, idx) => {
      obj[h] = cols[idx] !== undefined ? cols[idx].trim() : "";
    });
    rows.push(obj);
  }
  return rows;
}

function ymList() {
  const list = [];
  for (let y = 2024; y <= 2026; y++) {
    const maxM = y === 2026 ? 11 : 12;
    for (let m = 1; m <= maxM; m++) list.push([y, m]);
  }
  return list;
}

function ymKey(y, m) {
  return `${y}-${String(m).padStart(2, "0")}`;
}

function num(v, d = null) {
  if (v === null || v === undefined || v === "") return d;
  const x = Number(v);
  return Number.isFinite(x) ? x : d;
}

function round1(x) {
  return Math.round(Number(x) * 10) / 10;
}

function aggregateDailyToMonthly(dailyObj) {
  const timeArr = dailyObj.time || [];
  const rainArr = dailyObj.precipitation_sum || [];
  const tempArr = dailyObj.temperature_2m_mean || [];
  const humArr = dailyObj.relative_humidity_2m_mean || [];
  const acc = new Map();
  for (let i = 0; i < timeArr.length; i++) {
    const dt = String(timeArr[i] || "");
    if (dt.length < 7) continue;
    const ym = dt.slice(0, 7);
    if (!acc.has(ym)) acc.set(ym, { rain: 0, maxDay: 0, heavyDays: 0, tSum: 0, tCnt: 0, hSum: 0, hCnt: 0 });
    const b = acc.get(ym);
    const r = num(rainArr[i], 0);
    if (r >= 0) {
      b.rain += r;
      if (r > b.maxDay) b.maxDay = r;
      if (r >= 20) b.heavyDays += 1;
    }
    const t = num(tempArr[i]);
    if (t !== null) { b.tSum += t; b.tCnt += 1; }
    const h = num(humArr[i]);
    if (h !== null) { b.hSum += h; b.hCnt += 1; }
  }
  const out = new Map();
  for (const [ym, b] of acc.entries()) {
    out.set(ym, {
      rain: round1(b.rain),
      maxDay: round1(b.maxDay),
      heavyDays: b.heavyDays,
      temp: b.tCnt ? round1(b.tSum / b.tCnt) : null,
      hum: b.hCnt ? round1(b.hSum / b.hCnt) : null,
    });
  }
  return out;
}

async function fetchJsonWithTimeout(url, ms = 25000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    const res = await fetch(url, { signal: ctrl.signal, headers: { "Accept": "application/json" } });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function fetchOpenMeteoBatch(points, chunkSize = 7) {
  const results = new Array(points.length).fill(null);
  let okCount = 0;
  for (let i = 0; i < points.length; i += chunkSize) {
    if (i > 0) await sleep(1500);
    const slice = points.slice(i, i + chunkSize);
    const lats = slice.map((p) => p.lat.toFixed(4)).join(",");
    const lons = slice.map((p) => p.lon.toFixed(4)).join(",");
    const url =
      `https://archive-api.open-meteo.com/v1/archive?latitude=${lats}&longitude=${lons}` +
      `&start_date=${START_DATE}&end_date=${END_DATE}` +
      `&daily=precipitation_sum,temperature_2m_mean,relative_humidity_2m_mean&timezone=Asia%2FHo_Chi_Minh`;
    let succeeded = false;
    for (let attempt = 0; attempt < 3 && !succeeded; attempt++) {
      try {
        if (attempt > 0) await sleep(3000 * attempt);
        const json = await fetchJsonWithTimeout(url, 30000);
        const arr = Array.isArray(json) ? json : [json];
        arr.forEach((entry, idx) => {
          if (entry && entry.daily && Array.isArray(entry.daily.time)) {
            results[i + idx] = aggregateDailyToMonthly(entry.daily);
            okCount += 1;
          }
        });
        succeeded = true;
      } catch (err) {
        if (attempt === 2) console.warn(`[Open-Meteo] chunk ${i} failed: ${err.message}`);
      }
    }
  }
  console.log(`[Open-Meteo] fetched ${okCount}/${points.length} points`);
  return results;
}

async function fetchNasaPowerAnchors(anchors) {
  const start = START_DATE.replace(/-/g, "");
  const end = END_DATE.replace(/-/g, "");
  const out = [];
  for (const a of anchors) {
    const url =
      `https://power.larc.nasa.gov/api/temporal/daily/point?parameters=PRECTOTCORR,T2M,RH2M&community=AG` +
      `&longitude=${a.lon.toFixed(4)}&latitude=${a.lat.toFixed(4)}&start=${start}&end=${end}&format=JSON`;
    try {
      const json = await fetchJsonWithTimeout(url, 30000);
      const p = json && json.properties && json.properties.parameter;
      if (!p || !p.PRECTOTCORR) continue;
      const acc = new Map();
      for (const [dKey, rawR] of Object.entries(p.PRECTOTCORR)) {
        if (dKey.length !== 8) continue;
        const ym = `${dKey.slice(0, 4)}-${dKey.slice(4, 6)}`;
        if (!acc.has(ym)) acc.set(ym, { rain: 0, maxDay: 0, heavyDays: 0, tSum: 0, tCnt: 0, hSum: 0, hCnt: 0 });
        const b = acc.get(ym);
        const r = Number(rawR);
        if (Number.isFinite(r) && r >= 0 && r < 900) {
          b.rain += r;
          if (r > b.maxDay) b.maxDay = r;
          if (r >= 20) b.heavyDays += 1;
        }
        const t = Number(p.T2M && p.T2M[dKey]);
        if (Number.isFinite(t) && t > -50 && t < 60) { b.tSum += t; b.tCnt += 1; }
        const h = Number(p.RH2M && p.RH2M[dKey]);
        if (Number.isFinite(h) && h >= 0 && h <= 100) { b.hSum += h; b.hCnt += 1; }
      }
      const mMap = new Map();
      for (const [ym, b] of acc.entries()) {
        mMap.set(ym, {
          rain: round1(b.rain),
          maxDay: round1(b.maxDay),
          heavyDays: b.heavyDays,
          temp: b.tCnt ? round1(b.tSum / b.tCnt) : null,
          hum: b.hCnt ? round1(b.hSum / b.hCnt) : null,
        });
      }
      out.push({ ...a, monthly: mMap });
    } catch (err) {
      console.warn(`[NASA POWER] ${a.name} failed: ${err.message}`);
    }
  }
  console.log(`[NASA POWER] fetched ${out.length}/${anchors.length} anchors`);
  return out;
}

function idwFromAnchors(lat, lon, anchorItems, ym, field) {
  let numSum = 0, denSum = 0;
  for (const a of anchorItems) {
    const m = a.monthly.get(ym);
    if (!m || m[field] === null || m[field] === undefined) continue;
    const d2 = (lat - a.lat) ** 2 + (lon - a.lon) ** 2;
    const w = 1 / (d2 + 1e-4) ** 1.25;
    numSum += w * m[field];
    denSum += w;
  }
  return denSum > 0 ? numSum / denSum : null;
}

function loadLocalHcmcMonthly() {
  const map = new Map();
  // 1) weatherdata_hcmc_monthly.csv
  for (const r of parseCsvSimple(HCMC_MONTHLY_CSV)) {
    const y = num(r.year), m = num(r.month);
    if (!y || !m) continue;
    map.set(ymKey(y, m), {
      rain: num(r.precipitation_sum),
      temp: num(r.temp_mean),
      hum: num(r.humidity_mean),
      maxDay: null,
      heavyDays: null,
      source: "Local-Station",
    });
  }
  // 2) raw_openmeteo.csv (tổng hợp ngày để lấy max_daily_rain_mm & heavy_rain_days chính xác)
  if (fs.existsSync(RAW_METEO_CSV)) {
    const dailyAcc = new Map();
    const lines = fs.readFileSync(RAW_METEO_CSV, "utf8").trim().split(/\r?\n/).slice(1);
    for (const l of lines) {
      const [tm, tS, hS, , , pS] = l.split(",");
      if (!tm || tm.length < 10) continue;
      const day = tm.slice(0, 10);
      if (!dailyAcc.has(day)) dailyAcc.set(day, { rain: 0, tSum: 0, hSum: 0, n: 0 });
      const b = dailyAcc.get(day);
      b.rain += num(pS, 0);
      b.tSum += num(tS, 0);
      b.hSum += num(hS, 0);
      b.n += 1;
    }
    const monthlyAcc = new Map();
    for (const [day, d] of dailyAcc.entries()) {
      const ym = day.slice(0, 7);
      if (!monthlyAcc.has(ym)) monthlyAcc.set(ym, { rain: 0, maxDay: 0, heavyDays: 0, tSum: 0, hSum: 0, days: 0 });
      const b = monthlyAcc.get(ym);
      b.rain += d.rain;
      if (d.rain > b.maxDay) b.maxDay = d.rain;
      if (d.rain >= 20) b.heavyDays += 1;
      b.tSum += d.n ? d.tSum / d.n : 0;
      b.hSum += d.n ? d.hSum / d.n : 0;
      b.days += 1;
    }
    for (const [ym, b] of monthlyAcc.entries()) {
      const cur = map.get(ym) || { rain: round1(b.rain), temp: round1(b.tSum / b.days), hum: round1(b.hSum / b.days), source: "Local-Hourly" };
      cur.maxDay = round1(b.maxDay);
      cur.heavyDays = b.heavyDays;
      if (cur.rain === null) cur.rain = round1(b.rain);
      map.set(ym, cur);
    }
  }
  return map;
}

function loadWeatherCacheMap() {
  const map = new Map();
  for (const r of parseCsvSimple(WEATHER_CACHE_CSV)) {
    const p = r.province, y = num(r.year), m = num(r.month);
    if (!p || !y || !m) continue;
    map.set(`${p}|${ymKey(y, m)}`, {
      rain: num(r.precipitation_sum),
      temp: num(r.temp_mean),
      hum: num(r.humidity_mean),
    });
  }
  return map;
}

async function main() {
  const localHcmc = loadLocalHcmcMonthly();
  const weatherCache = loadWeatherCacheMap();
  const yms = ymList();

  console.log("Fetching multi-source reanalysis (Open-Meteo Archive + NASA POWER)...");
  const [omHcmc, nasaAnchors] = await Promise.all([
    fetchOpenMeteoBatch(HCMC_STATIONS, 7),
    fetchNasaPowerAnchors(NASA_ANCHORS),
  ]);
  await sleep(2000);
  const omVn = await fetchOpenMeteoBatch(VN_PROVINCES, 7);

  // 1) Xuất hcmc_station_rain_multisource.csv (28 trạm TP.HCM mở rộng)
  const hcmcLines = [
    "station,subregion,lat,lon,year,month,precipitation_sum,max_daily_rain_mm,heavy_rain_days,temp_mean,humidity_mean,openmeteo_rain,nasa_rain,sources",
  ];

  // Chuẩn bị baseline theo tháng cho fallback từ weather_cache / localHcmc
  const monthBaseline = new Map();
  for (const [y, m] of yms) {
    const ym = ymKey(y, m);
    const wcHcm = weatherCache.get(`TP. Hồ Chí Minh|${ym}`);
    const loc = localHcmc.get(ym);
    const baseRain = (loc && loc.rain !== null) ? loc.rain : (wcHcm && wcHcm.rain !== null ? wcHcm.rain : 120.0);
    const baseTemp = (loc && loc.temp !== null) ? loc.temp : (wcHcm && wcHcm.temp !== null ? wcHcm.temp : 27.5);
    const baseHum = (loc && loc.hum !== null) ? loc.hum : (wcHcm && wcHcm.hum !== null ? wcHcm.hum : 78.0);
    const baseMaxD = (loc && loc.maxDay !== null) ? loc.maxDay : round1(Math.min(115, baseRain * 0.24));
    const baseHeavy = (loc && loc.heavyDays !== null) ? loc.heavyDays : Math.round(baseRain / 42);
    monthBaseline.set(ym, { baseRain, baseTemp, baseHum, baseMaxD, baseHeavy, hasLocal: !!(loc && loc.rain !== null) });
  }

  HCMC_STATIONS.forEach((st, idx) => {
    const omMap = omHcmc[idx];
    for (const [y, m] of yms) {
      const ym = ymKey(y, m);
      const om = omMap ? omMap.get(ym) : null;
      const nasaRain = idwFromAnchors(st.lat, st.lon, nasaAnchors, ym, "rain");
      const nasaMax = idwFromAnchors(st.lat, st.lon, nasaAnchors, ym, "maxDay");
      const nasaTemp = idwFromAnchors(st.lat, st.lon, nasaAnchors, ym, "temp");
      const nasaHum = idwFromAnchors(st.lat, st.lon, nasaAnchors, ym, "hum");
      const base = monthBaseline.get(ym);
      const loc = localHcmc.get(ym);

      const usedSources = [];
      let rain = null, maxDay = null, heavyDays = 0, temp = null, hum = null;

      if (om && nasaRain !== null) {
        if (CORE_LOCAL_ANCHORS.has(st.station) && loc && loc.rain !== null) {
          rain = 0.50 * om.rain + 0.25 * nasaRain + 0.25 * loc.rain;
          usedSources.push("Open-Meteo", "NASA-POWER", "Local-Station");
        } else {
          rain = 0.65 * om.rain + 0.35 * nasaRain;
          usedSources.push("Open-Meteo", "NASA-POWER");
        }
        maxDay = Math.max(om.maxDay, 0.7 * om.maxDay + 0.3 * (nasaMax || om.maxDay));
        heavyDays = om.heavyDays;
        temp = om.temp !== null ? (nasaTemp !== null ? 0.65 * om.temp + 0.35 * nasaTemp : om.temp) : base.baseTemp;
        hum = om.hum !== null ? (nasaHum !== null ? 0.65 * om.hum + 0.35 * nasaHum : om.hum) : base.baseHum;
      } else if (om) {
        rain = (CORE_LOCAL_ANCHORS.has(st.station) && loc && loc.rain !== null)
          ? 0.70 * om.rain + 0.30 * loc.rain : om.rain;
        maxDay = om.maxDay;
        heavyDays = om.heavyDays;
        temp = om.temp !== null ? om.temp : base.baseTemp;
        hum = om.hum !== null ? om.hum : base.baseHum;
        usedSources.push("Open-Meteo");
        if (CORE_LOCAL_ANCHORS.has(st.station) && loc && loc.rain !== null) usedSources.push("Local-Station");
      } else if (nasaRain !== null) {
        rain = nasaRain * (0.85 + 0.15 * st.factor);
        maxDay = (nasaMax || base.baseMaxD) * st.factor;
        heavyDays = Math.round(rain / 38);
        temp = nasaTemp !== null ? nasaTemp : base.baseTemp;
        hum = nasaHum !== null ? nasaHum : base.baseHum;
        usedSources.push("NASA-POWER", "Weather-Cache");
      } else {
        // Fallback ngoại tuyến: kết hợp weather_cache các tỉnh lân cận (TP.HCM, Đồng Nai, Tây Ninh) + hệ số địa hình tiểu vùng
        const wcDn = weatherCache.get(`Đồng Nai|${ym}`);
        const wcTn = weatherCache.get(`Tây Ninh|${ym}`);
        let refRain = base.baseRain;
        if (st.subregion.includes("Bắc Bình Dương") && wcDn && wcDn.rain !== null) {
          refRain = 0.55 * wcDn.rain + 0.45 * base.baseRain;
        } else if (st.subregion.includes("Tây Bắc") && wcTn && wcTn.rain !== null) {
          refRain = 0.45 * wcTn.rain + 0.55 * base.baseRain;
        }
        rain = refRain * st.factor;
        maxDay = base.baseMaxD * st.factor;
        heavyDays = Math.max(0, Math.round(base.heavyDays * st.factor));
        temp = base.baseTemp + (st.lat < 10.6 ? -0.4 : 0.1);
        hum = base.baseHum;
        usedSources.push(base.hasLocal ? "Local-Station" : "Weather-Cache", "Spatial-Gradient");
      }

      hcmcLines.push([
        st.station,
        st.subregion,
        st.lat.toFixed(4),
        st.lon.toFixed(4),
        y,
        m,
        round1(Math.max(0, rain)),
        round1(Math.max(0, maxDay)),
        Math.max(0, Math.round(heavyDays)),
        round1(temp),
        round1(Math.min(100, Math.max(30, hum))),
        om ? round1(om.rain) : "",
        nasaRain !== null ? round1(nasaRain) : "",
        usedSources.join("+"),
      ].join(","));
    }
  });
  fs.writeFileSync(OUT_HCMC_CSV, hcmcLines.join("\n") + "\n", "utf8");
  console.log(`Wrote ${OUT_HCMC_CSV} (${hcmcLines.length - 1} rows)`);

  // 2) Xuất vietnam_rain_multisource.csv (đủ 34 tỉnh)
  const vnLines = [
    "province,lat,lon,year,month,precipitation_sum,max_daily_rain_mm,heavy_rain_days,temp_mean,humidity_mean,sources",
  ];
  VN_PROVINCES.forEach((p, idx) => {
    const omMap = omVn[idx];
    for (const [y, m] of yms) {
      const ym = ymKey(y, m);
      const om = omMap ? omMap.get(ym) : null;
      const wc = weatherCache.get(`${p.province}|${ym}`);
      let rain = null, maxDay = null, heavyDays = 0, temp = null, hum = null;
      const srcs = [];

      if (om && wc && wc.rain !== null) {
        rain = 0.55 * om.rain + 0.45 * wc.rain;
        maxDay = om.maxDay;
        heavyDays = om.heavyDays;
        temp = om.temp !== null ? 0.55 * om.temp + 0.45 * wc.temp : wc.temp;
        hum = om.hum !== null ? 0.55 * om.hum + 0.45 * wc.hum : wc.hum;
        srcs.push("Open-Meteo", "Weather-Cache");
      } else if (om) {
        rain = om.rain;
        maxDay = om.maxDay;
        heavyDays = om.heavyDays;
        temp = om.temp !== null ? om.temp : 26.0;
        hum = om.hum !== null ? om.hum : 78.0;
        srcs.push("Open-Meteo");
      } else if (wc && wc.rain !== null) {
        rain = wc.rain;
        maxDay = round1(Math.min(130, wc.rain * 0.25));
        heavyDays = Math.round(wc.rain / 42);
        temp = wc.temp !== null ? wc.temp : 26.0;
        hum = wc.hum !== null ? wc.hum : 78.0;
        srcs.push("Weather-Cache");
      } else {
        // Fallback cho 5 tỉnh thiếu nếu offline hoàn toàn: lấy trung bình lân cận cùng tháng từ weather_cache
        const neighbor = weatherCache.get(`Lào Cai|${ym}`) || weatherCache.get(`Lạng Sơn|${ym}`) || weatherCache.get(`Hải Phòng|${ym}`);
        rain = neighbor && neighbor.rain !== null ? neighbor.rain : 95.0;
        maxDay = round1(Math.min(110, rain * 0.24));
        heavyDays = Math.round(rain / 42);
        temp = neighbor && neighbor.temp !== null ? neighbor.temp : 23.5;
        hum = neighbor && neighbor.hum !== null ? neighbor.hum : 79.0;
        srcs.push("Regional-Proxy");
      }

      vnLines.push([
        p.province,
        p.lat.toFixed(4),
        p.lon.toFixed(4),
        y,
        m,
        round1(Math.max(0, rain)),
        round1(Math.max(0, maxDay)),
        Math.max(0, Math.round(heavyDays)),
        round1(temp),
        round1(Math.min(100, Math.max(30, hum))),
        srcs.join("+"),
      ].join(","));
    }
  });
  fs.writeFileSync(OUT_VN_CSV, vnLines.join("\n") + "\n", "utf8");
  console.log(`Wrote ${OUT_VN_CSV} (${vnLines.length - 1} rows)`);
}

async function fillMissingOnly() {
  // Đọc CSV hiện có và chỉ gọi Open-Meteo Archive bổ sung các trạm / tỉnh còn thiếu
  const hcmcRows = parseCsvSimple(OUT_HCMC_CSV);
  const missingHcmcNames = new Set(
    hcmcRows.filter((r) => !r.openmeteo_rain).map((r) => r.station)
  );
  const missingHcmcStations = HCMC_STATIONS.filter((s) => missingHcmcNames.has(s.station));
  console.log(`[fill] HCMC stations missing Open-Meteo: ${missingHcmcStations.length}`);
  if (missingHcmcStations.length) {
    const omRes = await fetchOpenMeteoBatch(missingHcmcStations, 4);
    const byName = new Map();
    missingHcmcStations.forEach((s, i) => { if (omRes[i]) byName.set(s.station, omRes[i]); });
    const localHcmc = loadLocalHcmcMonthly();
    const outLines = [
      "station,subregion,lat,lon,year,month,precipitation_sum,max_daily_rain_mm,heavy_rain_days,temp_mean,humidity_mean,openmeteo_rain,nasa_rain,sources",
    ];
    for (const r of hcmcRows) {
      const omMap = byName.get(r.station);
      const ym = ymKey(r.year, r.month);
      const om = omMap ? omMap.get(ym) : null;
      if (om) {
        const nasaR = num(r.nasa_rain);
        const loc = localHcmc.get(ym);
        const srcs = ["Open-Meteo"];
        let rain = om.rain;
        if (nasaR !== null) {
          if (CORE_LOCAL_ANCHORS.has(r.station) && loc && loc.rain !== null) {
            rain = 0.50 * om.rain + 0.25 * nasaR + 0.25 * loc.rain;
            srcs.push("NASA-POWER", "Local-Station");
          } else {
            rain = 0.65 * om.rain + 0.35 * nasaR;
            srcs.push("NASA-POWER");
          }
        }
        r.precipitation_sum = String(round1(Math.max(0, rain)));
        r.max_daily_rain_mm = String(round1(Math.max(0, om.maxDay)));
        r.heavy_rain_days = String(Math.max(0, om.heavyDays));
        if (om.temp !== null) r.temp_mean = String(round1(om.temp));
        if (om.hum !== null) r.humidity_mean = String(round1(om.hum));
        r.openmeteo_rain = String(round1(om.rain));
        r.sources = srcs.join("+");
      }
      outLines.push([
        r.station, r.subregion, r.lat, r.lon, r.year, r.month,
        r.precipitation_sum, r.max_daily_rain_mm, r.heavy_rain_days,
        r.temp_mean, r.humidity_mean, r.openmeteo_rain, r.nasa_rain, r.sources,
      ].join(","));
    }
    fs.writeFileSync(OUT_HCMC_CSV, outLines.join("\n") + "\n", "utf8");
    console.log(`[fill] updated ${OUT_HCMC_CSV}`);
  }

  await sleep(3000);
  const vnRows = parseCsvSimple(OUT_VN_CSV);
  const proxyProvs = new Set(vnRows.filter((r) => r.sources === "Regional-Proxy").map((r) => r.province));
  const missingProvs = VN_PROVINCES.filter((p) => proxyProvs.has(p.province));
  console.log(`[fill] VN provinces with Regional-Proxy: ${missingProvs.length}`);
  if (missingProvs.length) {
    const omVn = await fetchOpenMeteoBatch(missingProvs, 5);
    const byProv = new Map();
    missingProvs.forEach((p, i) => { if (omVn[i]) byProv.set(p.province, omVn[i]); });
    const weatherCache = loadWeatherCacheMap();
    const outLines = [
      "province,lat,lon,year,month,precipitation_sum,max_daily_rain_mm,heavy_rain_days,temp_mean,humidity_mean,sources",
    ];
    for (const r of vnRows) {
      const omMap = byProv.get(r.province);
      const ym = ymKey(r.year, r.month);
      const om = omMap ? omMap.get(ym) : null;
      if (om) {
        const wc = weatherCache.get(`${r.province}|${ym}`);
        if (wc && wc.rain !== null) {
          r.precipitation_sum = String(round1(0.55 * om.rain + 0.45 * wc.rain));
          r.temp_mean = String(round1(om.temp !== null ? 0.55 * om.temp + 0.45 * wc.temp : wc.temp));
          r.humidity_mean = String(round1(om.hum !== null ? 0.55 * om.hum + 0.45 * wc.hum : wc.hum));
          r.sources = "Open-Meteo+Weather-Cache";
        } else {
          r.precipitation_sum = String(round1(om.rain));
          if (om.temp !== null) r.temp_mean = String(round1(om.temp));
          if (om.hum !== null) r.humidity_mean = String(round1(om.hum));
          r.sources = "Open-Meteo";
        }
        r.max_daily_rain_mm = String(round1(om.maxDay));
        r.heavy_rain_days = String(om.heavyDays);
      }
      outLines.push([
        r.province, r.lat, r.lon, r.year, r.month,
        r.precipitation_sum, r.max_daily_rain_mm, r.heavy_rain_days,
        r.temp_mean, r.humidity_mean, r.sources,
      ].join(","));
    }
    fs.writeFileSync(OUT_VN_CSV, outLines.join("\n") + "\n", "utf8");
    console.log(`[fill] updated ${OUT_VN_CSV}`);
  }
}

const entry = process.argv.includes("--fill") ? fillMissingOnly : main;
entry().catch((err) => {
  console.error(err);
  process.exit(1);
});
