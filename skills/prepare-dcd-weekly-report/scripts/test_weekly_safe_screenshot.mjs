import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { performance } from 'node:perf_hooks';
import {
  captureWeeklyScreenshot, planWeeklyScreenshot, readWeeklyPngDimensions, readWeeklyImageDimensions,
  WEEKLY_SCREENSHOT_LIMITS, readWeeklyViewportMetricsInPage,
} from './weekly_safe_screenshot.mjs';

function metrics(width = 1440, height = 900, dpr = 2) {
  return { viewport: { width, height }, devicePixelRatio: dpr,
    visualViewport: { width, height, scale: 1, offsetLeft: 0, offsetTop: 0 } };
}

// Synthetic PNG IHDR only. These tests validate header/size gates, not a PNG
// decoder, a real screenshot, image rendering, or the browser allocation path.
function pngHeader(width, height, { depth = 8, color = 6, interlaced = 0 } = {}) {
  const bytes = Buffer.alloc(33);
  Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]).copy(bytes);
  bytes.writeUInt32BE(13, 8);
  bytes.write('IHDR', 12);
  bytes.writeUInt32BE(width, 16);
  bytes.writeUInt32BE(height, 20);
  bytes[24] = depth;
  bytes[25] = color;
  bytes[28] = interlaced;
  let crc = 0xffffffff;
  for (let i = 12; i < 29; i += 1) {
    crc ^= bytes[i];
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  bytes.writeUInt32BE((crc ^ 0xffffffff) >>> 0, 29);
  return bytes;
}

function jpegSegment(marker, payload) {
  const bytes = Buffer.alloc(payload.length + 4);
  bytes[0] = 0xff; bytes[1] = marker;
  bytes.writeUInt16BE(payload.length + 2, 2);
  Buffer.from(payload).copy(bytes, 4);
  return bytes;
}

// Synthetic header + first scan boundary. Entropy data is not a real encoded
// image; this exercises read-only header parsing, not decode/render validity.
function jpegHeader(width, height, { frame = 0xc0, precision = 8, includeFrame = true, includeScan = true } = {}) {
  const frameSegment = jpegSegment(frame, [precision, height >> 8, height & 255, width >> 8, width & 255,
    3, 1, 0x11, 0, 2, 0x11, 0, 3, 0x11, 0]);
  return Buffer.concat([
    Buffer.from([0xff, 0xd8]),
    jpegSegment(0xe0, [74, 70, 73, 70, 0, 1, 1, 0, 0, 1, 0, 1, 0, 0]),
    ...(includeFrame ? [frameSegment] : []),
    ...(includeScan ? [jpegSegment(0xda, [3, 1, 0, 2, 0, 3, 0, 0, 63, 0]), Buffer.from([0])] : []),
    Buffer.from([0xff, 0xd9]),
  ]);
}

function harness({ currentMetrics = metrics(), evaluate, screenshot, factory = captureWeeklyScreenshot } = {}) {
  const events = [];
  const tab = {
    playwright: { evaluate: async (reader) => {
      events.push(['evaluate', reader]);
      assert.equal(typeof reader, 'function', 'Live metrics evaluate requires a real function, never a string fallback');
      return evaluate ? evaluate(reader) : currentMetrics;
    } },
    screenshot: async (options) => {
      events.push(['screenshot', options]);
      return screenshot ? screenshot(options) : pngHeader(
        Math.ceil(options.clip.width * currentMetrics.devicePixelRatio),
        Math.ceil(options.clip.height * currentMetrics.devicePixelRatio));
    },
    getScreenshot() { throw new Error('Unbounded wrapper must not run'); },
    setViewportSize() { throw new Error('Viewport must not change'); },
    resize() { throw new Error('No resize fallback'); },
    reload() { throw new Error('No reload fallback'); },
  };
  let clock = 100;
  return { events, tab, capture: (request = {}) => factory({ tab, request, now: () => clock++ }) };
}

function captures(h) { return h.events.filter(entry => entry[0] === 'screenshot'); }
function code(expected) { return error => error.code === expected; }

function vmApi() {
  const source = readFileSync(new URL('./weekly_safe_screenshot.mjs', import.meta.url), 'utf8')
    .replace("import { performance } from 'node:perf_hooks';", '')
    .replaceAll('export ', '');
  const context = vm.createContext({ performance });
  return vm.runInContext(`${source}\n({captureWeeklyScreenshot, planWeeklyScreenshot, readWeeklyPngDimensions});`, context);
}

test('one default viewport read, one bounded capture, real header dimensions and timing', async () => {
  const h = harness();
  const result = await h.capture();
  assert.deepEqual(h.events.map(entry => entry[0]), ['evaluate', 'screenshot']);
  assert.equal(h.events[0][1], readWeeklyViewportMetricsInPage);
  assert.deepEqual(result.requestedBounds, { fullPage: false, clip: { x: 0, y: 0, width: 1440, height: 900 } });
  assert.deepEqual(result.dimensions, { width: 2880, height: 1800, pixels: 5_184_000, byteLength: 33 });
  assert.deepEqual(result.expectedDimensions, { minWidth: 2880, maxWidth: 2880, minHeight: 1800, maxHeight: 1800 });
  assert.deepEqual(result.expectedCssDimensions, { width: 1440, height: 900 });
  assert.equal(result.outputScaleMode, 'device');
  assert.deepEqual(result.timing, { startedAtMs: 100, metricsMs: 1, captureMs: 1, validationMs: 1, totalMs: 4 });
  assert.equal(result.status, 'CAPTURED');
  assert.equal(result.mimeType, 'image/png');
  assert.equal(result.captureAttempts, 1);
  assert.equal(result.cropped, false);
  assert.ok(Object.isFrozen(result.requestedBounds.clip));
  assert.ok(Object.isFrozen(result.metrics.viewport));
});

test('default large, known viewport gets a smaller screen-contained request, never a resize', async () => {
  const h = harness({ currentMetrics: metrics(8192, 8192, 4) });
  const result = await h.capture();
  assert.equal(result.cropped, true);
  assert.equal(result.requestedBounds.fullPage, false);
  assert.equal(result.requestedBounds.clip.x, 0);
  assert.equal(result.requestedBounds.clip.y, 0);
  assert.ok(result.dimensions.pixels <= 10_000_000);
  assert.ok(result.dimensions.width <= 4096 && result.dimensions.height <= 4096);
  assert.ok(result.requestedBounds.clip.width < 8192 && result.requestedBounds.clip.height < 8192);
  assert.equal(captures(h).length, 1);
});

test('the incident 32896 x 16592 request and suspicious metrics are blocked without capture', async () => {
  const incidentRequest = { clip: { x: 0, y: 0, width: 32896, height: 16592 } };
  assert.throws(() => planWeeklyScreenshot(metrics(), incidentRequest), code('CLIP_LIMIT'));
  const requestHarness = harness();
  await assert.rejects(requestHarness.capture(incidentRequest), code('CLIP_LIMIT'));
  assert.equal(requestHarness.events.length, 0);
  const metricsHarness = harness({ currentMetrics: metrics(32896, 16592, 1) });
  await assert.rejects(metricsHarness.capture(), code('INVALID_METRICS'));
  assert.equal(captures(metricsHarness).length, 0);
  assert.equal(metricsHarness.events.length, 1);
});

test('explicit clip observes device pixels, area, current visible bounds and integer arithmetic', async () => {
  const cases = [
    [{ clip: { x: 0, y: 0, width: 4096, height: 3000 } }, metrics(5000, 4000, 1), 'PIXEL_LIMIT'],
    [{ clip: { x: 0, y: 0, width: 2100, height: 500 } }, metrics(2200, 1000, 2), 'PIXEL_LIMIT'],
    [{ clip: { x: 100, y: 10, width: 1400, height: 100 } }, metrics(), 'CLIP_OUTSIDE_VIEWPORT'],
    [{ clip: { x: 0, y: 0, width: 100.5, height: 50 } }, metrics(), 'INVALID_CLIP'],
    [{ clip: { x: -1, y: 0, width: 100, height: 50 } }, metrics(), 'INVALID_CLIP'],
    [{ clip: { x: 0, y: 0, width: 0, height: 50 } }, metrics(), 'INVALID_CLIP'],
    [{ clip: { x: 0, y: 0, width: Infinity, height: 50 } }, metrics(), 'INVALID_CLIP'],
    [{ clip: { x: Number.MAX_SAFE_INTEGER, y: 0, width: 1, height: 1 } }, metrics(), 'INVALID_CLIP'],
    [{ clip: { x: 0, y: 0, width: Number.MAX_VALUE, height: Number.MAX_VALUE } }, metrics(), 'INVALID_CLIP'],
  ];
  for (const [request, currentMetrics, expectedCode] of cases) {
    const h = harness({ currentMetrics });
    await assert.rejects(h.capture(request), code(expectedCode));
    assert.equal(captures(h).length, 0);
  }
});

test('full-page, unknown options, underspecified clip and data accessors fail before reading UI', async () => {
  let getterCalled = false;
  const getterRequest = Object.defineProperty({}, 'clip', { enumerable: true, get() { getterCalled = true; return {}; } });
  const requests = [
    { fullPage: true }, { fullPage: 'false' }, { fullPage: undefined }, { style: 'body {zoom: .1}' },
    { emit: false }, { scale: 'css' }, { clip: { width: 100, height: 100 } },
    { clip: { x: 0, y: 0, width: 100, height: 100, scale: 1 } }, { clip: null },
    { clip: undefined }, null, [], new Date(), getterRequest,
  ];
  for (const request of requests) {
    const h = harness();
    await assert.rejects(h.capture(request));
    assert.equal(h.events.length, 0);
  }
  assert.equal(getterCalled, false);
});

test('misspelled or misplaced capture options cannot silently become a default capture', async () => {
  for (const extra of [{ fullPage: true }, { options: { fullPage: true } }, { style: 'any' }, { request: undefined }]) {
    const h = harness();
    await assert.rejects(captureWeeklyScreenshot({ tab: h.tab, ...extra }));
    assert.equal(h.events.length, 0);
  }
});

test('unknown, nonfinite, unreasonable and ambiguous visual viewport metrics never capture', async () => {
  const invalid = [null, {}, { viewport: { width: 100, height: 100 }, devicePixelRatio: 1 }];
  for (const value of [undefined, NaN, Infinity, 0, -1, '2', 5]) {
    const input = metrics(); input.devicePixelRatio = value; invalid.push(input);
  }
  for (const value of [NaN, Infinity, 0, -1, '1440', 8193]) {
    const input = metrics(); input.viewport.width = value; invalid.push(input);
  }
  for (const [key, value] of [['scale', 2], ['scale', 0], ['offsetLeft', 1], ['offsetTop', 1],
    ['width', 99999], ['height', 0], ['width', NaN], ['offsetTop', Infinity]]) {
    const input = metrics(); input.visualViewport[key] = value; invalid.push(input);
  }
  const missingVisual = metrics(); missingVisual.visualViewport = undefined; invalid.push(missingVisual);
  for (const currentMetrics of invalid) {
    const h = harness({ currentMetrics });
    await assert.rejects(h.capture());
    assert.equal(h.events.length, 1);
    assert.equal(captures(h).length, 0);
  }
});

test('an explicitly unavailable visualViewport is distinct from unknown metrics', async () => {
  const currentMetrics = metrics(); currentMetrics.visualViewport = null;
  const h = harness({ currentMetrics });
  const result = await h.capture({ fullPage: false, clip: { x: 50, y: 60, width: 100, height: 80 } });
  assert.equal(result.metrics.visualViewport, null);
  assert.deepEqual(result.dimensions, { width: 200, height: 160, pixels: 32000, byteLength: 33 });
});

test('visual viewport is used for screen-contained clipping without changing its scale', async () => {
  const currentMetrics = metrics();
  currentMetrics.visualViewport.width = 1300.25;
  currentMetrics.visualViewport.height = 800.75;
  const h = harness({ currentMetrics });
  const result = await h.capture();
  assert.deepEqual(result.requestedBounds.clip, { x: 0, y: 0, width: 1300, height: 800 });
  assert.equal(result.metrics.visualViewport.scale, 1);
});

test('actual oversized output is rejected after one capture, with real dimensions in the error', async () => {
  for (const [width, height] of [[32896, 16592], [4096, 3000], [4097, 10]]) {
    const h = harness({ screenshot: () => pngHeader(width, height) });
    await assert.rejects(h.capture(), error => {
      assert.equal(error.code, 'OUTPUT_PIXEL_LIMIT');
      assert.equal(error.details.width, width);
      assert.equal(error.details.height, height);
      assert.equal(error.details.captureAttempts, 1);
      assert.equal(error.details.phase, 'image-validation');
      return true;
    });
    assert.equal(captures(h).length, 1);
  }
});

test('bounded output with the wrong scale or dimensions is not reported as success', async () => {
  for (const [width, height] of [[2160, 1350], [2881, 1800], [2880, 1790], [1, 1]]) {
    const h = harness({ screenshot: () => pngHeader(width, height) });
    await assert.rejects(h.capture(), code('OUTPUT_DIMENSION_MISMATCH'));
    assert.equal(captures(h).length, 1);
  }
});

test('fractional device scale permits only the actual rounding interval', async () => {
  for (const rounding of [Math.floor, Math.ceil]) {
    const h = harness({ currentMetrics: metrics(1001, 701, 1.25), screenshot: options =>
      pngHeader(rounding(options.clip.width * 1.25), rounding(options.clip.height * 1.25)) });
    const result = await h.capture();
    assert.ok(result.dimensions.width === 1251 || result.dimensions.width === 1252);
  }
});

test('PNG encoded byte limit, signature, header, checksum, depth and container type are guarded', () => {
  const tooLong = new Uint8Array(WEEKLY_SCREENSHOT_LIMITS.maxPngBytes + 1);
  assert.throws(() => readWeeklyPngDimensions(tooLong), code('PNG_BYTE_LIMIT'));
  assert.throws(() => readWeeklyPngDimensions(new Uint8Array(32)), code('PNG_BYTE_LIMIT'));
  for (const invalid of [new Uint8ClampedArray(33), new Uint16Array(33), new DataView(new ArrayBuffer(33)),
    { data: pngHeader(1, 1), mimeType: 'image/png' }, Array.from(pngHeader(1, 1)), 'data:image/png;base64,abc']) {
    assert.throws(() => readWeeklyPngDimensions(invalid), code('UNSUPPORTED_IMAGE'));
  }
  for (const offset of [0, 8, 12, 29]) {
    const bytes = pngHeader(10, 10); bytes[offset] ^= 1;
    assert.throws(() => readWeeklyPngDimensions(bytes), code('INVALID_PNG'));
  }
  assert.throws(() => readWeeklyPngDimensions(pngHeader(0, 10)), code('OUTPUT_PIXEL_LIMIT'));
  for (const options of [{ depth: 16 }, { color: 0 }, { color: 3 }, { interlaced: 1 }]) {
    assert.throws(() => readWeeklyPngDimensions(pngHeader(10, 10, options)), code('UNSUPPORTED_PNG'));
  }
  assert.equal(readWeeklyPngDimensions(pngHeader(10, 10, { color: 2 })).width, 10);
});

test('malformed returned bytes stop after the single capture', async () => {
  for (const returned of [new Uint8Array(1), new Uint8Array(33), { data: 'not-png', mimeType: 'image/png' }]) {
    const h = harness({ screenshot: () => returned });
    await assert.rejects(h.capture());
    assert.equal(h.events.length, 2);
    assert.equal(captures(h).length, 1);
  }
});

test('JPEG SOF dimensions and true MIME type are read without decoding or conversion', async () => {
  for (const frame of [0xc0, 0xc1, 0xc2]) {
    const raw = jpegHeader(2400, 1600, { frame });
    const dimensions = readWeeklyImageDimensions(raw);
    assert.equal(dimensions.mimeType, 'image/jpeg');
    assert.equal(dimensions.width, 2400);
    assert.equal(dimensions.height, 1600);
    assert.equal(dimensions.pixels, 3_840_000);
    assert.equal(dimensions.byteLength, raw.byteLength);
  }
  const bytes = jpegHeader(2400, 1600);
  const h = harness({ screenshot: () => bytes });
  const result = await h.capture({ clip: { x: 0, y: 0, width: 1200, height: 800 } });
  assert.equal(result.bytes, bytes);
  assert.equal(result.mimeType, 'image/jpeg');
  assert.equal(result.dimensions.width, 2400);
  assert.equal(result.dimensions.height, 1600);
  assert.equal(captures(h).length, 1);
  assert.equal(readWeeklyImageDimensions(pngHeader(20, 10)).mimeType, 'image/png');
});

test('JPEG hard pixel/area limits and observed-DPR dimensions match the PNG gate', async () => {
  for (const [width, height] of [[32896, 16592], [4096, 3000], [4097, 10], [0, 10]]) {
    assert.throws(() => readWeeklyImageDimensions(jpegHeader(width, height)), code('OUTPUT_PIXEL_LIMIT'));
  }
  const h = harness({ screenshot: () => jpegHeader(2160, 1350) });
  await assert.rejects(h.capture(), code('OUTPUT_DIMENSION_MISMATCH'));
  assert.equal(captures(h).length, 1);
  assert.throws(() => readWeeklyImageDimensions(new Uint8Array(WEEKLY_SCREENSHOT_LIMITS.maxImageBytes + 1)),
    code('IMAGE_BYTE_LIMIT'));
});

test('JPEG requires SOF and first SOS, valid precision and a complete end marker', () => {
  assert.throws(() => readWeeklyImageDimensions(jpegHeader(20, 10, { includeFrame: false })), code('JPEG_MISSING_SOF'));
  assert.throws(() => readWeeklyImageDimensions(jpegHeader(20, 10, { includeFrame: false, includeScan: false })), code('JPEG_MISSING_SOF'));
  assert.throws(() => readWeeklyImageDimensions(jpegHeader(20, 10, { includeScan: false })), code('JPEG_MISSING_SOS'));
  assert.throws(() => readWeeklyImageDimensions(jpegHeader(20, 10, { precision: 12 })), code('UNSUPPORTED_JPEG'));
  assert.throws(() => readWeeklyImageDimensions(jpegHeader(20, 10, { frame: 0xc3 })), code('UNSUPPORTED_JPEG'));
  assert.throws(() => readWeeklyImageDimensions(jpegHeader(20, 10).subarray(0, -1)), code('INVALID_JPEG'));
});

test('JPEG segment traversal rejects truncated, undersized, overflowing and corrupt headers', () => {
  const wrap = middle => Buffer.concat([Buffer.from([0xff, 0xd8]), Buffer.from(middle), Buffer.from([0xff, 0xd9])]);
  for (const bytes of [
    wrap([0xff, 0xe0]), wrap([0xff, 0xe0, 0]), wrap([0xff, 0xe0, 0, 0]), wrap([0xff, 0xe0, 0, 1]),
    wrap([0xff, 0xe0, 0xff, 0xff, 1]), wrap([0, 0xe0, 0, 2]), wrap([0xff, 0x00, 0, 2]),
    wrap([0xff, 0xd8]), wrap([0xff, 0xd0]), wrap([0xff, 0xc0, 0, 2]),
    wrap(jpegSegment(0xc0, [8, 0, 10, 0, 20, 3, 1, 0x11, 0])),
  ]) {
    assert.throws(() => readWeeklyImageDimensions(bytes), code('INVALID_JPEG_SEGMENT'));
  }
  const invalidComponent = jpegHeader(20, 10);
  const sof = invalidComponent.indexOf(Buffer.from([0xff, 0xc0]));
  invalidComponent[sof + 13] = invalidComponent[sof + 10]; // Duplicate component ID.
  assert.throws(() => readWeeklyImageDimensions(invalidComponent), code('INVALID_JPEG_SEGMENT'));
  const invalidScan = jpegHeader(20, 10);
  const sos = invalidScan.indexOf(Buffer.from([0xff, 0xda]));
  invalidScan[sos + 5] = 99;
  assert.throws(() => readWeeklyImageDimensions(invalidScan), code('INVALID_JPEG_SEGMENT'));
});

test('JPEG cannot bypass format checks by adding a PNG prefix or using a guessed wrapper', () => {
  const disguised = Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), jpegHeader(20, 10)]);
  assert.throws(() => readWeeklyImageDimensions(disguised), code('INVALID_PNG'));
  assert.throws(() => readWeeklyPngDimensions(jpegHeader(20, 10)), code('INVALID_PNG'));
  assert.throws(() => readWeeklyImageDimensions({ data: jpegHeader(20, 10), mimeType: 'image/jpeg' }), code('UNSUPPORTED_IMAGE'));
  const foreign = vm.runInNewContext(`new Uint8Array(${JSON.stringify([...jpegHeader(20, 10)])})`);
  assert.equal(readWeeklyImageDimensions(foreign).width, 20);
});

test('DPR 2 allows exactly complete CSS or device pixel dimensions for PNG and JPEG', async () => {
  const request = { clip: { x: 0, y: 0, width: 1200, height: 800 } };
  for (const encode of [pngHeader, jpegHeader]) {
    for (const [width, height, mode] of [[1200, 800, 'css'], [2400, 1600, 'device']]) {
      const h = harness({ screenshot: () => encode(width, height) });
      const result = await h.capture(request);
      assert.equal(result.outputScaleMode, mode);
      assert.equal(result.dimensions.width, width);
      assert.equal(result.dimensions.height, height);
      assert.deepEqual(result.expectedCssDimensions, { width: 1200, height: 800 });
      assert.equal(captures(h).length, 1);
    }
    for (const [width, height] of [[1800, 1200], [1200, 1600], [2400, 800], [1800, 800], [1201, 800], [2399, 1600]]) {
      const h = harness({ screenshot: () => encode(width, height) });
      await assert.rejects(h.capture(request), code('OUTPUT_DIMENSION_MISMATCH'));
      assert.equal(captures(h).length, 1);
    }
  }
});

test('identical CSS/device dimensions report their ambiguity rather than inventing a scale source', async () => {
  const h = harness({ currentMetrics: metrics(1200, 800, 1) });
  assert.equal((await h.capture()).outputScaleMode, 'css-and-device');
});

test('DPR below 1 budgets against CSS pixels and rejects larger explicit requests before capture', async () => {
  const currentMetrics = metrics(8192, 8192, 0.5);
  const plan = planWeeklyScreenshot(currentMetrics);
  assert.equal(plan.budgetScale, 1);
  const clip = plan.requestedBounds.clip;
  assert.ok(clip.width <= 4096 && clip.height <= 4096 && clip.width * clip.height <= 10_000_000);
  assert.equal(plan.pixelBounds.width, clip.width);
  assert.equal(plan.expectedDimensions.maxWidth, Math.ceil(clip.width * 0.5));
  assert.equal(plan.expectedCssDimensions.width, clip.width);
  for (const outputScale of [1, 0.5]) {
    const h = harness({ currentMetrics, screenshot: options =>
      jpegHeader(Math.ceil(options.clip.width * outputScale), Math.ceil(options.clip.height * outputScale)) });
    const result = await h.capture();
    assert.equal(result.outputScaleMode, outputScale === 1 ? 'css' : 'device');
    assert.ok(result.dimensions.pixels <= 10_000_000);
  }
  for (const explicit of [{ x: 0, y: 0, width: 4096, height: 3000 }, { x: 0, y: 0, width: 4097, height: 10 }]) {
    const h = harness({ currentMetrics });
    await assert.rejects(h.capture({ clip: explicit }), code('PIXEL_LIMIT'));
    assert.equal(captures(h).length, 0);
  }
});

test('metrics/capture errors remain failures, with no retry, fallback or screenshot wrapper', async () => {
  const original = new Error('host dispatch failed');
  const before = harness({ evaluate: () => { throw original; } });
  await assert.rejects(before.capture(), error => {
    assert.equal(error.code, 'METRICS_FAILED');
    assert.equal(error.cause, original);
    assert.equal(error.details.captureAttempts, 0);
    return true;
  });
  assert.equal(captures(before).length, 0);
  const during = harness({ screenshot: () => { throw original; } });
  await assert.rejects(during.capture(), error => {
    assert.equal(error.code, 'CAPTURE_FAILED');
    assert.equal(error.cause, original);
    assert.equal(error.details.captureAttempts, 1);
    return true;
  });
  assert.equal(captures(during).length, 1);
  assert.equal(during.events.length, 2);
});

test('a pending host promise is awaited, rejects concurrent attempts and is not abandoned', async () => {
  let resolveCapture;
  const h = harness({ screenshot: () => new Promise(resolve => { resolveCapture = resolve; }) });
  let settled = false;
  const pending = h.capture().finally(() => { settled = true; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(settled, false);
  await assert.rejects(h.capture(), code('SCREENSHOT_BUSY'));
  assert.equal(captures(h).length, 1);
  resolveCapture(pngHeader(2880, 1800));
  const result = await pending;
  assert.equal(result.status, 'CAPTURED');
  assert.equal(settled, true);
});

test('asynchronously rejected capture settles before its per-tab lock is released', async () => {
  let rejectCapture;
  const h = harness({ screenshot: () => new Promise((_resolve, reject) => { rejectCapture = reject; }) });
  const pending = h.capture();
  const observed = assert.rejects(pending, code('CAPTURE_FAILED'));
  await new Promise(resolve => setImmediate(resolve));
  await assert.rejects(h.capture(), code('SCREENSHOT_BUSY'));
  rejectCapture(new Error('late host rejection'));
  await observed;
  h.tab.screenshot = async () => pngHeader(2880, 1800);
  assert.equal((await h.capture()).status, 'CAPTURED');
});

test('host-realm metrics/options/Uint8Array work in a VM and VM values work in the host', async () => {
  const api = vmApi();
  const h = harness({ factory: api.captureWeeklyScreenshot });
  const result = await h.capture({ clip: { x: 0, y: 0, width: 100, height: 100 } });
  assert.equal(result.dimensions.width, 200);
  assert.equal(captures(h).length, 1);
  const foreignMetrics = vm.runInNewContext(`(${JSON.stringify(metrics())})`);
  const foreignRequest = vm.runInNewContext('({clip:{x:0,y:0,width:100,height:100}})');
  assert.equal(planWeeklyScreenshot(foreignMetrics, foreignRequest).pixelBounds.width, 200);
  const foreignBytes = vm.runInNewContext(`new Uint8Array(${JSON.stringify([...pngHeader(200, 200)])})`);
  assert.equal(readWeeklyPngDimensions(foreignBytes).width, 200);
});

test('request is frozen before the asynchronous metrics read', async () => {
  const request = { clip: { x: 0, y: 0, width: 100, height: 100 } };
  const h = harness({ evaluate: async () => {
    request.clip.width = 32896;
    request.fullPage = true;
    return metrics();
  } });
  const result = await h.capture(request);
  assert.equal(result.requestedBounds.fullPage, false);
  assert.equal(result.requestedBounds.clip.width, 100);
  assert.equal(captures(h).length, 1);
});

test('the real metrics function serializes without a closure and only observes the current window', () => {
  const current = metrics();
  const context = vm.createContext({ window: Object.freeze({
    innerWidth: current.viewport.width, innerHeight: current.viewport.height,
    devicePixelRatio: current.devicePixelRatio, visualViewport: Object.freeze(current.visualViewport),
  }) });
  assert.equal(typeof readWeeklyViewportMetricsInPage, 'function');
  const source = Function.prototype.toString.call(readWeeklyViewportMetricsInPage);
  const actual = vm.runInContext(`(${source})()`, context);
  assert.equal(JSON.stringify(actual), JSON.stringify(current));
  assert.doesNotMatch(source, /scrollWidth|scrollHeight|zoom|resize|setAttribute/);
});

test('capture sends a real function that the host can serialize into an isolated page context', async () => {
  for (const factory of [captureWeeklyScreenshot, vmApi().captureWeeklyScreenshot]) {
    const currentMetrics = metrics(2056, 1093, 2);
    const h = harness({ factory, currentMetrics, evaluate: reader => {
      assert.equal(typeof reader, 'function');
      return vm.runInNewContext(`(${Function.prototype.toString.call(reader)})()`, { window: {
        innerWidth: 2056, innerHeight: 1093, devicePixelRatio: 2,
        visualViewport: { width: 2056, height: 1093, scale: 1, offsetLeft: 0, offsetTop: 0 },
      } });
    } });
    const result = await h.capture();
    assert.equal(result.dimensions.width, 4096);
    assert.equal(result.dimensions.height, 2176);
    assert.equal(h.events.length, 2);
    assert.equal(captures(h).length, 1);
  }
});

test('an undefined evaluate result blocks capture without any string or other fallback', async () => {
  const h = harness({ evaluate: reader => {
    assert.equal(typeof reader, 'function');
    return undefined;
  } });
  await assert.rejects(h.capture(), code('INVALID_DATA'));
  assert.equal(h.events.length, 1);
  assert.equal(captures(h).length, 0);
});

test('planning defaults stay within caps over a grid of supported viewports and DPRs', () => {
  for (const width of [320, 1001, 1440, 2560, 4096, 8192]) {
    for (const height of [240, 701, 900, 1600, 4000, 8192]) {
      for (const dpr of [0.25, 0.5, 1, 1.25, 2, 2.75, 4]) {
        const plan = planWeeklyScreenshot(metrics(width, height, dpr));
        assert.ok(plan.pixelBounds.width <= 4096 && plan.pixelBounds.height <= 4096);
        assert.ok(plan.pixelBounds.pixels <= 10_000_000);
        assert.ok(plan.requestedBounds.clip.width <= width && plan.requestedBounds.clip.height <= height);
      }
    }
  }
});
