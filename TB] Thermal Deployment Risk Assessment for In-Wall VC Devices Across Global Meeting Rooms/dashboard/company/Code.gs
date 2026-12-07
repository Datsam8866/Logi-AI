const TITLE = 'Meeting Room Thermal Deployment Risk';
const MINUTE_US = 60000000;
const QUARTER_US = 15 * MINUTE_US;
const DAY_US = 24 * 60 * MINUTE_US;

function doGet() {
  return HtmlService.createHtmlOutputFromFile('Index')
    .setTitle(TITLE)
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

function readBytes_(start, end) {
  const url = 'https://www.googleapis.com/drive/v3/files/' + encodeURIComponent(PACK_FILE_ID) + '?alt=media';
  const response = UrlFetchApp.fetch(url, {
    headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken(), Range: 'bytes=' + start + '-' + end},
    muteHttpExceptions: true,
  });
  if (response.getResponseCode() !== 206) {
    let reason = '';
    try {
      const error = JSON.parse(response.getContentText()).error;
      reason = error?.details?.find(detail => detail.reason)?.reason || error?.errors?.[0]?.reason || error?.status || '';
    } catch (_) {
      // A proxy can return a non-JSON error page.
    }
    console.error('Drive snapshot range HTTP ' + response.getResponseCode() + (reason ? ' ' + reason : ''));
    throw new Error('The company telemetry snapshot is unavailable.');
  }
  const bytes = response.getContent();
  if (bytes.length !== end - start + 1) throw new Error('The telemetry snapshot could not be read in full.');
  return bytes;
}

function decode_(bytes) {
  return JSON.parse(Utilities.ungzip(Utilities.newBlob(bytes, 'application/x-gzip')).getDataAsString('UTF-8'));
}

function readBlock_(range) {
  if (!range) throw new Error('No company data exists for the selected scope.');
  const [start, length] = range;
  return decode_(readBytes_(start, start + length - 1));
}

function getDashboardData(action, params) {
  const threshold = Number(params.threshold);
  const window = params.window;
  const country = String(params.country ?? '');
  const site = String(params.site ?? '');
  if (![30, 35].includes(threshold) || !['daytime', 'all-hours'].includes(window) ||
      !/^(?:[A-Z]{2})?$/.test(country) || !/^\d*$/.test(site)) {
    throw new Error('Invalid thermal risk filters.');
  }
  const scope = threshold + '/' + window + '/';
  if (action === 'overview') {
    const data = readBlock_(CATALOGUE.aggregates['overview/' + scope + country]);
    const selected = data.sites.find(row => String(row.site_id) === site);
    if (selected) data.summary = selected;
    data.rooms = selected ? data.rooms.filter(row => String(row.site_id) === site) : [];
    return data;
  }
  if (action === 'questions') {
    const question = params.question;
    if (!['sites', 'countries', 'recurrence', 'duration', 'coverage', 'regional'].includes(question)) {
      throw new Error('Unknown engineering question.');
    }
    const global = ['countries', 'regional'].includes(question);
    const key = 'question/' + scope + (global ? '//' : country + '/' + site + '/') + question;
    return readBlock_(CATALOGUE.aggregates[key]);
  }
  if (action === 'room') {
    const room = params.room || '';
    if (!/^[A-Za-z0-9-]+$/.test(room)) throw new Error('Select a valid room.');
    const entry = CATALOGUE.rooms[site + '/' + room];
    if (!entry) throw new Error('Select a room at this site.');
    return roomDetail_(entry, Number(site), threshold, window, params.day);
  }
  throw new Error('Unknown dashboard request.');
}

function iso_(micros) {
  const seconds = Math.floor(micros / 1000000);
  const fraction = micros - seconds * 1000000;
  const plain = new Date(seconds * 1000).toISOString().slice(0, 19);
  return fraction ? plain + '.' + String(fraction).padStart(6, '0') : plain;
}

function shiftDate_(day, days) {
  return new Date(Date.parse(day) + days * DAY_US / 1000).toISOString().slice(0, 10);
}

function median_(values) {
  values.sort((a, b) => a - b);
  const middle = Math.floor(values.length / 2);
  return values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2;
}

function dailyCoverage_(daily, hotDays) {
  const firstDay = daily[0].day;
  const lastDay = daily[daily.length - 1].day;
  const spanDays = 1 + Math.round((Date.parse(lastDay) - Date.parse(firstDay)) * 1000 / DAY_US);
  const indexed = new Map(daily.map(row => [row.day, row]));
  const gaps = [];
  let observed = 0;
  for (let i = 0; i < spanDays; i++) {
    const date = shiftDate_(firstDay, i);
    const row = indexed.get(date);
    if (row && row.window_readings) {
      observed++;
      continue;
    }
    const status = row ? 'Outside window only' : 'No telemetry';
    const last = gaps[gaps.length - 1];
    if (last && last.status === status && shiftDate_(last.last_day, 1) === date) {
      last.last_day = date;
      last.days++;
    } else gaps.push({first_day:date, last_day:date, days:1, status});
  }
  return {
    coverage: {first_day:firstDay, last_day:lastDay, span_days:spanDays, observed_days:observed,
      hot_days:hotDays.length, no_telemetry_days:spanDays-daily.length, outside_window_days:daily.length-observed},
    coverage_gaps: gaps,
  };
}

function roomEpisodes_(selected, threshold, peak, reading) {
  const traces = new Map();
  for (const row of selected) {
    const key = row[2] + '/' + row[3];
    if (!traces.has(key)) traces.set(key, new Map());
    const timestamps = traces.get(key);
    if (!timestamps.has(row[4]) || timestamps.get(row[4])[6] < row[6]) timestamps.set(row[4], row);
  }
  const episodes = [];
  let core = null;
  for (const rows of traces.values()) {
    let sequence = [];
    function finish() {
      if (!sequence.length) return;
      const first = sequence[0], last = sequence[sequence.length - 1];
      const start = reading(first), end = reading(last);
      const episode = {
        device: start.device, zone: start.zone, first_local: start.local_time, last_local: end.local_time,
        start_utc: start.utc, end_utc: end.utc, minutes: (last[4] - first[4]) / MINUTE_US,
        peak_c: Math.max(...sequence.map(row => row[6])), above_readings: sequence.length,
      };
      episodes.push(episode);
      if (first[2] === peak[2] && first[3] === peak[3] && first[4] <= peak[4] && peak[4] <= last[4]) core = episode;
      sequence = [];
    }
    for (const row of rows.values()) {
      if (row[6] <= threshold || (sequence.length && row[4] - sequence[sequence.length - 1][4] > QUARTER_US)) finish();
      if (row[6] > threshold) sequence.push(row);
    }
    finish();
  }
  episodes.sort((a, b) => a.start_utc.localeCompare(b.start_utc));
  return {events: episodes, peak_event: core};
}

function roomDetail_([group, room, dailyStart, dailyLength], site, threshold, window, selectedDay) {
  const daytime = window === 'daytime';
  const offset = daytime ? 3 : 0;
  const history = readBlock_([dailyStart, dailyLength]);
  let best = null;
  const daily = history.map(([day, stats]) => {
    const row = {day, readings:stats[0], window_readings:stats[offset], target_max_c:stats[offset+1]};
    if (row.window_readings) {
      const rank = [row.target_max_c, stats[offset+2]];
      if (!best || rank[0] > best[1][0] || (rank[0] === best[1][0] && rank[1] < best[1][1])) best = [day, rank];
    }
    return row;
  });
  const hotDays = daily.filter(row => row.target_max_c > threshold);
  const coverage = dailyCoverage_(daily, hotDays);
  if (!best) return {...coverage, daily, hot_days:hotDays, peak:null};
  const date = daily.some(row => row.day === selectedDay && row.window_readings) ? selectedDay : best[0];
  const indexed = readBlock_(CATALOGUE.groups[group]);
  const dates = Array.from({length:15}, (_, i) => shiftDate_(date, i - 7));
  const ranges = dates.map(day => indexed[day]).filter(Boolean);
  const start = ranges[0][0], [endStart, endLength] = ranges[ranges.length - 1];
  const bytes = readBytes_(start, endStart + endLength - 1);
  const local = row => row[4] + row[5] * MINUTE_US;
  const hour = row => Math.floor(local(row) / (60 * MINUTE_US)) % 24;
  const inWindow = row => !daytime || (hour(row) >= 8 && hour(row) < 20);
  const target = row => row[0] === site && row[1] === room;
  const localRows = new Map(daily.map(row => [row.day, row]));
  const devices = new Map(), comparisonDays = [], comparisonBins = [];
  const readings = [];
  const reading = row => {
    if (!devices.has(row[2])) devices.set(row[2], 'Device ' + (devices.size + 1));
    return {utc:iso_(row[4]), local_time:iso_(local(row)), zone:CATALOGUE.zones[row[3]],
      device:devices.get(row[2]), temperature:row[6]};
  };
  for (const day of dates) {
    const range = indexed[day];
    const selected = range ? decode_(bytes.slice(range[0] - start, range[0] - start + range[1])) : [];
    const bins = new Map(), peers = new Set();
    let peerMax = null;
    for (const row of selected) {
      if (!inWindow(row)) continue;
      const chosen = target(row);
      if (!chosen && row[1] === room) continue;
      if (chosen && day === date) readings.push(row);
      if (!chosen) { peers.add(row[1]); peerMax = Math.max(peerMax ?? -Infinity, row[6]); }
      const bucket = Math.floor(local(row) / QUARTER_US) * QUARTER_US;
      if (!bins.has(bucket)) bins.set(bucket, new Map());
      const bin = bins.get(bucket);
      if (!bin.has(row[1])) bin.set(row[1], []);
      bin.get(row[1]).push(row[6]);
    }
    const dayReadings = localRows.get(day);
    comparisonDays.push({
      day, status: dayReadings ? (dayReadings.window_readings ? 'Observed' : 'Outside window only')
        : (day < coverage.coverage.first_day || day > coverage.coverage.last_day ? 'Outside observed span' : 'No telemetry'),
      target_readings:dayReadings?.window_readings || 0, target_max_c:dayReadings?.target_max_c ?? null,
      peer_count:peers.size, peer_max_c:peerMax,
    });
    for (const bucket of [...bins.keys()].sort((a,b) => a-b)) {
      const groups = bins.get(bucket), chosen = groups.get(room);
      groups.delete(room);
      const peerMedians = [...groups.values()].map(median_);
      comparisonBins.push({bin_start:iso_(bucket), target_median_c:chosen ? median_(chosen) : null,
        peer_median_c:peerMedians.length ? median_(peerMedians) : null});
    }
  }
  const trace = readings.map(reading);
  const peakRow = readings.reduce((peak, row) => row[6] > peak[6] ? row : peak);
  return {...coverage, daily, hot_days:hotDays, peak:{day:date, ...reading(peakRow)}, trace,
    ...roomEpisodes_(readings, threshold, peakRow, reading), comparison_days:comparisonDays, comparison_bins:comparisonBins};
}
