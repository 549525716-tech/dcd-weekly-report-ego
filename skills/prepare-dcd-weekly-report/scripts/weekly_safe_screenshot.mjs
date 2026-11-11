/**
 * Bounded screenshot of an already-owned tab. No acquisition, resize, zoom,
 * full-page wrapper, image editing, retry, fallback, or release operation.
 *
 * Host contract: tab.playwright.evaluate(function) returns the read-only metrics
 * below; tab.screenshot({fullPage:false, clip}) returns PNG/JPEG Uint8Array bytes.
 * clip is in CSS viewport pixels. Only unpinched, unpanned visual viewports are
 * supported: uncertain coordinate/scale semantics fail before capture.
 * The host may return CSS pixels or device pixels. These are two separate
 * complete dimension matches, never a continuous interval between the scales.
 *
 * Limits constrain our request, not an independently malfunctioning browser.
 * Image header validation detects an oversized returned image only after capture;
 * it cannot undo a host allocation or guarantee Chrome will not crash.
 */
import { performance } from 'node:perf_hooks';

export const WEEKLY_SCREENSHOT_LIMITS = Object.freeze({
  maxPixelEdge: 4096,
  maxPixels: 10_000_000,
  maxImageBytes: 40 * 1024 * 1024,
  // Retained for the public PNG-only reader's compatibility.
  maxPngBytes: 40 * 1024 * 1024,
  maxViewportCssEdge: 8192,
  minDevicePixelRatio: 0.25,
  maxDevicePixelRatio: 4,
});

// Pass a real function, not a source string: the supported live runtime returns
// undefined for a function-shaped string. This reader has no module closures;
// the host may serialize it with Function#toString into the page context.
export function readWeeklyViewportMetricsInPage() {
  const visual = window.visualViewport;
  return {
    viewport: { width: window.innerWidth, height: window.innerHeight },
    devicePixelRatio: window.devicePixelRatio,
    visualViewport: visual == null ? null : {
      width: visual.width, height: visual.height, scale: visual.scale,
      offsetLeft: visual.offsetLeft, offsetTop: visual.offsetTop
    }
  };
}

export class WeeklyScreenshotError extends Error {
  constructor(code, message, details = {}, cause) {
    super(message, cause === undefined ? undefined : { cause });
    this.name = 'WeeklyScreenshotError';
    this.code = code;
    this.details = details;
  }
}

function check(condition, code, message, details) {
  if (!condition) throw new WeeklyScreenshotError(code, message, details);
}

// Structured data may originate in the host or another VM. Never rely on
// instanceof or absolute prototype identity, and do not invoke field getters.
function record(value, required, optional = [], label = 'object') {
  check(value !== null && typeof value === 'object' && !Array.isArray(value),
    'INVALID_DATA', `${label} must be a plain data object`);
  const prototype = Object.getPrototypeOf(value);
  const constructor = prototype && Object.getOwnPropertyDescriptor(prototype, 'constructor')?.value;
  check(prototype === null || (Object.getPrototypeOf(prototype) === null &&
    typeof constructor === 'function' &&
    Function.prototype.toString.call(constructor) === Function.prototype.toString.call(Object)),
  'INVALID_DATA', `${label} must be a plain data object`);
  const keys = Reflect.ownKeys(value);
  const allowed = new Set([...required, ...optional]);
  check(keys.every(key => typeof key === 'string' && allowed.has(key)) &&
    required.every(key => keys.includes(key)), 'INVALID_DATA', `${label} has missing or unsupported fields`);
  const result = {};
  for (const key of keys) {
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    check(descriptor?.enumerable === true && Object.hasOwn(descriptor, 'value'),
      'INVALID_DATA', `${label}.${key} must be an enumerable data field`);
    result[key] = descriptor.value;
  }
  return result;
}

function normalizeRequest(request) {
  const input = record(request, [], ['clip', 'fullPage'], 'request');
  check(!Object.hasOwn(input, 'fullPage') || input.fullPage === false,
    'FULL_PAGE_FORBIDDEN', 'Only fullPage:false is supported');
  if (!Object.hasOwn(input, 'clip')) return Object.freeze({ fullPage: false });
  const clip = record(input.clip, ['x', 'y', 'width', 'height'], [], 'clip');
  for (const key of ['x', 'y', 'width', 'height']) {
    check(Number.isSafeInteger(clip[key]) && clip[key] >= (['x', 'y'].includes(key) ? 0 : 1),
      'INVALID_CLIP', `clip.${key} must be a bounded integer CSS pixel value`);
  }
  check(Number.isSafeInteger(clip.x + clip.width) && Number.isSafeInteger(clip.y + clip.height),
    'INVALID_CLIP', 'Clip coordinate addition overflow');
  check(clip.x + clip.width <= WEEKLY_SCREENSHOT_LIMITS.maxViewportCssEdge &&
    clip.y + clip.height <= WEEKLY_SCREENSHOT_LIMITS.maxViewportCssEdge,
  'CLIP_LIMIT', 'Clip exceeds the hard CSS viewport bound');
  return Object.freeze({ fullPage: false, clip: Object.freeze(clip) });
}

function normalizeMetrics(raw) {
  const input = record(raw, ['viewport', 'devicePixelRatio', 'visualViewport'], [], 'metrics');
  const viewport = record(input.viewport, ['width', 'height'], [], 'viewport');
  const limits = WEEKLY_SCREENSHOT_LIMITS;
  for (const key of ['width', 'height']) {
    check(Number.isFinite(viewport[key]) && viewport[key] >= 1 && viewport[key] <= limits.maxViewportCssEdge,
      'INVALID_METRICS', `Unknown or unreasonable viewport ${key}`);
  }
  const dpr = input.devicePixelRatio;
  check(Number.isFinite(dpr) && dpr >= limits.minDevicePixelRatio && dpr <= limits.maxDevicePixelRatio,
    'INVALID_METRICS', 'Unknown or unreasonable devicePixelRatio');
  let visualViewport = null;
  if (input.visualViewport !== null) {
    const visual = record(input.visualViewport, ['width', 'height', 'scale', 'offsetLeft', 'offsetTop'], [], 'visualViewport');
    check(Object.values(visual).every(Number.isFinite), 'INVALID_METRICS', 'Unknown visual viewport metrics');
    check(visual.width >= 1 && visual.height >= 1 && visual.width <= viewport.width + 1 &&
      visual.height <= viewport.height + 1, 'INVALID_METRICS', 'Visual viewport does not fit the layout viewport');
    check(visual.scale === 1 && visual.offsetLeft === 0 && visual.offsetTop === 0,
      'UNSUPPORTED_VISUAL_VIEWPORT', 'Pinched or panned visual viewport coordinates are not supported');
    visualViewport = Object.freeze(visual);
  }
  return Object.freeze({ viewport: Object.freeze(viewport), devicePixelRatio: dpr, visualViewport });
}

function pixelBounds(clip, dpr) {
  const width = Math.ceil(clip.width * dpr);
  const height = Math.ceil(clip.height * dpr);
  check(Number.isSafeInteger(width) && Number.isSafeInteger(height) && Number.isSafeInteger(width * height),
    'PIXEL_LIMIT', 'Unsafe pixel dimension arithmetic');
  const pixels = width * height;
  const limits = WEEKLY_SCREENSHOT_LIMITS;
  check(width >= 1 && height >= 1 && width <= limits.maxPixelEdge && height <= limits.maxPixelEdge &&
    pixels <= limits.maxPixels, 'PIXEL_LIMIT', 'Requested pixel dimensions exceed the hard bound', { width, height, pixels });
  return Object.freeze({ width, height, pixels });
}

/** Pure dry run: no browser calls, including for the 32896 x 16592 incident. */
export function planWeeklyScreenshot(rawMetrics, request = {}) {
  const input = normalizeRequest(request);
  const metrics = normalizeMetrics(rawMetrics);
  const dpr = metrics.devicePixelRatio;
  // CSS-pixel output must also fit the hard bound when browser zoom yields DPR < 1.
  const budgetScale = Math.max(1, dpr);
  const visibleWidth = Math.floor(Math.min(metrics.viewport.width, metrics.visualViewport?.width ?? metrics.viewport.width));
  const visibleHeight = Math.floor(Math.min(metrics.viewport.height, metrics.visualViewport?.height ?? metrics.viewport.height));
  let clip = input.clip;
  if (!clip) {
    const limits = WEEKLY_SCREENSHOT_LIMITS;
    // Reduce the requested rectangle itself. This does not resize the page or
    // capture a large image and downsample it afterwards.
    const fraction = Math.min(1, limits.maxPixelEdge / (visibleWidth * budgetScale),
      limits.maxPixelEdge / (visibleHeight * budgetScale),
      Math.sqrt(limits.maxPixels / (visibleWidth * budgetScale * visibleHeight * budgetScale)));
    const width = Math.floor(visibleWidth * fraction);
    const pixelWidth = Math.ceil(width * budgetScale);
    const height = Math.min(Math.floor(visibleHeight * fraction),
      Math.floor(Math.floor(limits.maxPixels / pixelWidth) / budgetScale));
    clip = Object.freeze({ x: 0, y: 0, width, height });
  }
  check(clip.x + clip.width <= visibleWidth && clip.y + clip.height <= visibleHeight,
    'CLIP_OUTSIDE_VIEWPORT', 'Clip must be entirely within the current visible viewport');
  const bounds = pixelBounds(clip, budgetScale);
  const expectedDimensions = Object.freeze({
    minWidth: Math.max(1, Math.floor(clip.width * dpr)), maxWidth: Math.ceil(clip.width * dpr),
    minHeight: Math.max(1, Math.floor(clip.height * dpr)), maxHeight: Math.ceil(clip.height * dpr),
  });
  const expectedCssDimensions = Object.freeze({ width: clip.width, height: clip.height });
  return Object.freeze({
    requestedBounds: Object.freeze({ fullPage: false, clip }),
    metrics, pixelBounds: bounds, budgetScale, expectedDimensions, expectedCssDimensions,
    cropped: clip.x !== 0 || clip.y !== 0 || clip.width < visibleWidth || clip.height < visibleHeight,
    limits: WEEKLY_SCREENSHOT_LIMITS,
  });
}

const typedArrayTag = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(Uint8Array.prototype), Symbol.toStringTag).get;
const pngSignature = [137, 80, 78, 71, 13, 10, 26, 10];

function requireImageBytes(bytes) {
  check(ArrayBuffer.isView(bytes) && typedArrayTag.call(bytes) === 'Uint8Array',
    'UNSUPPORTED_IMAGE', 'Screenshot must return Uint8Array image bytes, not a guessed image wrapper');
}

function actualDimensions(width, height, byteLength) {
  check(width >= 1 && height >= 1 && width <= WEEKLY_SCREENSHOT_LIMITS.maxPixelEdge &&
    height <= WEEKLY_SCREENSHOT_LIMITS.maxPixelEdge && width * height <= WEEKLY_SCREENSHOT_LIMITS.maxPixels,
  'OUTPUT_PIXEL_LIMIT', 'Actual image dimensions exceed the hard bound', { width, height, pixels: width * height });
  return Object.freeze({ width, height, pixels: width * height, byteLength });
}

function uint32(bytes, offset) {
  return bytes[offset] * 0x1000000 + bytes[offset + 1] * 0x10000 + bytes[offset + 2] * 0x100 + bytes[offset + 3];
}

function headerCrc(bytes) {
  let crc = 0xffffffff;
  for (let offset = 12; offset < 29; offset += 1) {
    crc ^= bytes[offset];
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

/** Read bytes only. Does not decode/edit pixels or certify full PNG integrity. */
export function readWeeklyPngDimensions(bytes) {
  requireImageBytes(bytes);
  const byteLength = bytes.byteLength;
  check(byteLength >= 33 && byteLength <= WEEKLY_SCREENSHOT_LIMITS.maxPngBytes,
    'PNG_BYTE_LIMIT', 'PNG is truncated or exceeds the encoded-byte hard limit', { byteLength });
  check(pngSignature.every((value, index) => bytes[index] === value) && uint32(bytes, 8) === 13 &&
    bytes[12] === 73 && bytes[13] === 72 && bytes[14] === 68 && bytes[15] === 82,
  'INVALID_PNG', 'PNG signature or leading IHDR is invalid');
  check(headerCrc(bytes) === uint32(bytes, 29), 'INVALID_PNG', 'PNG IHDR checksum is invalid');
  const width = uint32(bytes, 16);
  const height = uint32(bytes, 20);
  const dimensions = actualDimensions(width, height, byteLength);
  check(bytes[24] === 8 && [2, 6].includes(bytes[25]) && bytes[26] === 0 && bytes[27] === 0 && bytes[28] === 0,
    'UNSUPPORTED_PNG', 'Expected a non-interlaced 8-bit RGB/RGBA screenshot');
  return dimensions;
}

function uint16(bytes, offset) { return bytes[offset] * 256 + bytes[offset + 1]; }

/**
 * Read JPEG headers through the first SOS, with bounded segment traversal.
 * Does not decode entropy-coded data or certify full JPEG image integrity.
 */
function readJpegDimensions(bytes) {
  check(bytes.length >= 4 && bytes[0] === 0xff && bytes[1] === 0xd8 &&
    bytes[bytes.length - 2] === 0xff && bytes[bytes.length - 1] === 0xd9,
  'INVALID_JPEG', 'JPEG must have SOI and a complete final EOI marker');
  let offset = 2;
  let dimensions = null;
  let componentIds = null;
  const sofMarkers = new Set([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf]);
  while (offset < bytes.length - 2) {
    check(bytes[offset] === 0xff, 'INVALID_JPEG_SEGMENT', 'Missing JPEG segment marker');
    while (offset < bytes.length && bytes[offset] === 0xff) offset += 1;
    check(offset < bytes.length, 'INVALID_JPEG_SEGMENT', 'Truncated JPEG marker');
    const marker = bytes[offset++];
    if (marker === 0x01) continue; // TEM is the only allowed standalone pre-scan marker.
    check((marker >= 0xc0 && marker <= 0xcf) || (marker >= 0xda && marker <= 0xdf) ||
      (marker >= 0xe0 && marker <= 0xef) || marker === 0xfe,
    'INVALID_JPEG_SEGMENT', 'Unexpected JPEG marker before the first scan');
    check(offset + 2 <= bytes.length - 2, 'INVALID_JPEG_SEGMENT', 'Truncated JPEG segment length');
    const length = uint16(bytes, offset);
    const end = offset + length;
    check(length >= 2 && end <= bytes.length - 2, 'INVALID_JPEG_SEGMENT', 'JPEG segment exceeds the byte boundary');
    if (sofMarkers.has(marker)) {
      check(dimensions === null, 'INVALID_JPEG_SEGMENT', 'Multiple frame headers before the first scan');
      check(length >= 8, 'INVALID_JPEG_SEGMENT', 'Truncated JPEG frame header');
      const components = bytes[offset + 7];
      check(components >= 1 && components <= 4 && length === 8 + 3 * components,
        'INVALID_JPEG_SEGMENT', 'JPEG frame component count does not match segment length');
      check([0xc0, 0xc1, 0xc2].includes(marker) && bytes[offset + 2] === 8,
        'UNSUPPORTED_JPEG', 'Expected an 8-bit baseline, extended sequential or progressive JPEG');
      dimensions = actualDimensions(uint16(bytes, offset + 5), uint16(bytes, offset + 3), bytes.byteLength);
      componentIds = new Set();
      for (let index = 0; index < components; index += 1) {
        const base = offset + 8 + 3 * index;
        const id = bytes[base];
        const sampling = bytes[base + 1];
        check(!componentIds.has(id) && (sampling >> 4) >= 1 && (sampling >> 4) <= 4 &&
          (sampling & 15) >= 1 && (sampling & 15) <= 4 && bytes[base + 2] <= 3,
        'INVALID_JPEG_SEGMENT', 'Invalid or repeated JPEG frame component');
        componentIds.add(id);
      }
    }
    if (marker === 0xda) {
      check(dimensions !== null, 'JPEG_MISSING_SOF', 'JPEG scan appeared without a frame-size header');
      check(length >= 6, 'INVALID_JPEG_SEGMENT', 'Truncated JPEG scan header');
      const components = bytes[offset + 2];
      check(components >= 1 && components <= componentIds.size && length === 6 + 2 * components && end < bytes.length - 2,
        'INVALID_JPEG_SEGMENT', 'JPEG scan component count or data boundary is invalid');
      const scanned = new Set();
      for (let index = 0; index < components; index += 1) {
        const id = bytes[offset + 3 + 2 * index];
        const tables = bytes[offset + 4 + 2 * index];
        check(componentIds.has(id) && !scanned.has(id) && (tables >> 4) <= 3 && (tables & 15) <= 3,
          'INVALID_JPEG_SEGMENT', 'Invalid JPEG scan component or table selector');
        scanned.add(id);
      }
      return dimensions;
    }
    offset = end;
  }
  throw new WeeklyScreenshotError(dimensions ? 'JPEG_MISSING_SOS' : 'JPEG_MISSING_SOF',
    dimensions ? 'JPEG has no image scan' : 'JPEG has no frame-size header');
}

/** Format detection and read-only size checks; no image decode or conversion. */
export function readWeeklyImageDimensions(bytes) {
  requireImageBytes(bytes);
  check(bytes.byteLength >= 4 && bytes.byteLength <= WEEKLY_SCREENSHOT_LIMITS.maxImageBytes,
    'IMAGE_BYTE_LIMIT', 'Image is truncated or exceeds the encoded-byte hard limit', { byteLength: bytes.byteLength });
  if (pngSignature.every((value, index) => bytes[index] === value)) {
    return Object.freeze({ ...readWeeklyPngDimensions(bytes), mimeType: 'image/png' });
  }
  if (bytes[0] === 0xff && bytes[1] === 0xd8) {
    return Object.freeze({ ...readJpegDimensions(bytes), mimeType: 'image/jpeg' });
  }
  throw new WeeklyScreenshotError('UNSUPPORTED_IMAGE_FORMAT', 'Expected a PNG or JPEG screenshot signature');
}

const pendingTabs = new WeakSet();

/**
 * Exactly one metrics read and at most one capture. All returned host promises
 * are awaited to settlement: no timeout race or detached in-flight promise.
 * Return image bytes separately from metadata; do not print them into logs.
 */
export async function captureWeeklyScreenshot(options = {}) {
  const config = record(options, ['tab'], ['request', 'now'], 'capture options');
  const { tab } = config;
  const now = Object.hasOwn(config, 'now') ? config.now : () => performance.now();
  const input = normalizeRequest(Object.hasOwn(config, 'request') ? config.request : {});
  check(tab !== null && typeof tab === 'object' && typeof tab.playwright?.evaluate === 'function' &&
    typeof tab.screenshot === 'function', 'UNSUPPORTED_BINDING', 'A supported, already-owned screenshot tab is required');
  check(typeof now === 'function', 'INVALID_CLOCK', 'now must be a monotonic clock function');
  check(!pendingTabs.has(tab), 'SCREENSHOT_BUSY', 'This tab already has a pending safe screenshot');
  const evaluate = tab.playwright.evaluate.bind(tab.playwright);
  const screenshot = tab.screenshot.bind(tab);
  const timing = { startedAtMs: null, metricsMs: null, captureMs: null, validationMs: null, totalMs: null };
  let lastTime = -Infinity;
  function tick() {
    const value = now();
    check(Number.isFinite(value) && value >= lastTime, 'INVALID_CLOCK', 'Clock must return finite, monotonic milliseconds');
    lastTime = value;
    return value;
  }
  let phase = 'metrics';
  let plan = null;
  let captureAttempts = 0;
  pendingTabs.add(tab);
  try {
    timing.startedAtMs = tick();
    const metrics = await evaluate(readWeeklyViewportMetricsInPage);
    const metricsEnd = tick();
    timing.metricsMs = metricsEnd - timing.startedAtMs;
    phase = 'plan';
    plan = planWeeklyScreenshot(metrics, input);
    phase = 'capture';
    const captureStart = tick();
    captureAttempts = 1;
    const bytes = await screenshot(plan.requestedBounds);
    const captureEnd = tick();
    timing.captureMs = captureEnd - captureStart;
    phase = 'image-validation';
    const { mimeType, ...imageDimensions } = readWeeklyImageDimensions(bytes);
    const dimensions = Object.freeze(imageDimensions);
    const expected = plan.expectedDimensions;
    const css = plan.expectedCssDimensions;
    const matchesCss = dimensions.width === css.width && dimensions.height === css.height;
    const matchesDevice = dimensions.width >= expected.minWidth && dimensions.width <= expected.maxWidth &&
      dimensions.height >= expected.minHeight && dimensions.height <= expected.maxHeight;
    check(matchesCss || matchesDevice, 'OUTPUT_DIMENSION_MISMATCH',
      'Actual image dimensions match neither complete CSS-pixel nor complete device-pixel dimensions',
      { actual: dimensions, expected, expectedCssDimensions: css });
    const outputScaleMode = matchesCss && matchesDevice ? 'css-and-device' : matchesCss ? 'css' : 'device';
    const finished = tick();
    timing.validationMs = finished - captureEnd;
    timing.totalMs = finished - timing.startedAtMs;
    return Object.freeze({ status: 'CAPTURED', bytes, mimeType, dimensions, requestedBounds: plan.requestedBounds,
      metrics: plan.metrics, expectedDimensions: expected, expectedCssDimensions: css, outputScaleMode,
      cropped: plan.cropped,
      captureAttempts, timing: Object.freeze({ ...timing }) });
  } catch (error) {
    const ownError = error?.name === 'WeeklyScreenshotError' && typeof error?.code === 'string';
    throw new WeeklyScreenshotError(ownError ? error.code : `${phase.toUpperCase().replaceAll('-', '_')}_FAILED`,
      ownError ? error.message : `Safe screenshot stopped during ${phase}; no fallback or retry was attempted`,
      { ...(ownError ? error.details : {}), phase, captureAttempts, requestedBounds: plan?.requestedBounds ?? null,
        timing: Object.freeze({ ...timing }) }, error);
  } finally {
    pendingTabs.delete(tab);
  }
}
