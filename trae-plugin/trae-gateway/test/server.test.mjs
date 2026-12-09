// 服务层安全回归：存活探针、鉴权门、模型目录的默认策略、控制台的来源校验。
//
// 用原始 TCP socket 发请求而不是 fetch：fetch 会忽略手工设置的 Host 头，
// 无法覆盖 DNS rebinding 场景，也无法精确构造跨站 Origin。
// 子进程被沙箱禁止（EPERM）时把套件标记为 skip —— 环境限制不算代码缺陷。
import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 15_000 + Math.floor(Math.random() * 2000);
const API_KEY = 'sk-wb-test-security';

let child = null;
let tmpDir = null;
let spawnBlocked = false;

/** 原始 HTTP 请求，可自定义 Host / Origin / 请求头。 */
function raw(port, reqPath, { host, origin, method = 'GET', headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const sock = net.connect(port, '127.0.0.1', () => {
      let req = `${method} ${reqPath} HTTP/1.1\r\nHost: ${host || `127.0.0.1:${port}`}\r\nConnection: close\r\n`;
      if (origin) req += `Origin: ${origin}\r\n`;
      for (const [k, v] of Object.entries(headers)) req += `${k}: ${v}\r\n`;
      if (body !== undefined) req += `Content-Length: ${Buffer.byteLength(body)}\r\n`;
      req += '\r\n';
      sock.write(req);
      if (body !== undefined) sock.write(body);
    });
    let buf = '';
    sock.on('data', (d) => (buf += d));
    sock.on('close', () => resolve(buf));
    sock.on('error', reject);
    sock.setTimeout(10_000, () => { sock.destroy(); reject(new Error('socket timeout')); });
  });
}

const statusOf = (res) => Number((res.match(/^HTTP\/1\.1 (\d+)/) || [])[1]);

function startServer() {
  const logPath = path.join(tmpDir, 'server.log');
  const fd = fs.openSync(logPath, 'w');
  try {
    child = spawn(process.execPath, ['server.mjs'], {
      cwd: ROOT,
      env: { ...process.env, WB_CONFIG_DIR: tmpDir },
      stdio: ['ignore', fd, fd],
    });
  } catch (e) {
    if (e.code === 'EPERM') { spawnBlocked = true; return false; }
    throw e;
  }
  child.on('error', (e) => { if (e.code === 'EPERM') spawnBlocked = true; });
  return true;
}

const skip = (t) => {
  if (spawnBlocked) { t.skip('沙箱禁止子进程'); return true; }
  return false;
};

before(async () => {
  tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'wb-test-'));
  fs.writeFileSync(path.join(tmpDir, 'config.json'), JSON.stringify({
    host: '127.0.0.1',
    port: PORT,
    apiKey: API_KEY,
    defaultSite: 'cn-cli',
    defaultModel: 'm',
    defaultMaxTokens: 100,
    stripFields: [],
    sites: { 'cn-cli': { label: 'T', enabled: true, apiBase: 'https://copilot.tencent.com' } },
    modelRoutes: {},
    timeouts: { headerMs: 1000, idleMs: 1000, metaMs: 600 },
    models: [{ id: 'm', name: 'M' }],
    modelAliases: {},
  }, null, 2));

  if (!startServer()) return;

  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    if (spawnBlocked) return;
    try {
      const res = await raw(PORT, '/healthz');
      if (statusOf(res) === 200) return;
    } catch { /* 还没起来 */ }
    await new Promise((r) => setTimeout(r, 150));
  }
});

after(() => {
  if (child) { try { child.kill('SIGKILL'); } catch {} }
  if (tmpDir) { try { fs.rmSync(tmpDir, { recursive: true, force: true }); } catch {} }
});

describe('存活探针：不鉴权、不计限流', () => {
  test('/healthz 裸探返回 200', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/healthz');
    assert.equal(statusOf(res), 200);
    assert.match(res, /"ok":true/);
  });
});

describe('鉴权门', () => {
  test('未带 Key 访问 /status 返回 401', async (t) => {
    if (skip(t)) return;
    assert.equal(statusOf(await raw(PORT, '/status')), 401);
  });

  test('错误 Key 访问 /status 返回 401', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/status', { headers: { Authorization: 'Bearer wrong-key' } });
    assert.equal(statusOf(res), 401);
  });

  test('模型目录默认要求鉴权（modelsRequireKey 默认 true）', async (t) => {
    if (skip(t)) return;
    assert.equal(statusOf(await raw(PORT, '/v1/models')), 401);
  });

  test('带上正确 Key 后模型目录不再 401', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/v1/models', { headers: { Authorization: `Bearer ${API_KEY}` } });
    assert.notEqual(statusOf(res), 401);
  });

  test('根路径免鉴权，且响应里不出现完整 apiKey', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/');
    assert.equal(statusOf(res), 200);
    assert.ok(!res.includes(API_KEY), '响应中绝不能出现完整密钥');
  });
});

describe('控制台来源校验（防任意网页读取本机控制台）', () => {
  test('跨站 Origin 访问 /console 被拒', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/console', { origin: 'https://evil.example' });
    assert.equal(statusOf(res), 403);
  });

  test('回环 Origin 访问 /console 放行', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/console', { origin: `http://127.0.0.1:${PORT}` });
    assert.equal(statusOf(res), 200);
  });

  test('控制台响应带 X-Frame-Options: DENY', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/console', { origin: `http://127.0.0.1:${PORT}` });
    assert.match(res, /X-Frame-Options:\s*DENY/i);
  });

  test('非回环 Host 访问控制台被拒（DNS rebinding）', async (t) => {
    if (skip(t)) return;
    const res = await raw(PORT, '/console', { host: 'evil.example' });
    assert.equal(statusOf(res), 403);
  });
});