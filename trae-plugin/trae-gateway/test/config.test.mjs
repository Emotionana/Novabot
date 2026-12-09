// 配置层：默认值不变量 + 坏配置的自我修复。
// 配置坏了服务会「看起来正常」但行为全错（比如监听 0.0.0.0），所以每种修复都要有断言。
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { defaultConfig, validateConfig } from '../src/config.mjs';

describe('defaultConfig：安全默认值', () => {
  test('默认只监听回环地址', () => {
    assert.equal(defaultConfig().host, '127.0.0.1');
  });

  test('默认要求鉴权才能读模型目录（模型清单本身是侦察信息）', () => {
    assert.equal(defaultConfig().modelsRequireKey, true);
  });

  test('默认剥离客户端指纹并改写被拉黑的提示词片段', () => {
    const cfg = defaultConfig();
    assert.equal(cfg.stripClientFingerprint, true);
    // rewriteBannedPhrases 是可选开关：只有显式 false 才关闭
    assert.notEqual(cfg.rewriteBannedPhrases, false);
  });

  test('内置国内版 / 国际版站点齐全且默认启用', () => {
    const cfg = defaultConfig();
    for (const site of ['cn-cli', 'intl-cli', 'intl-work']) {
      assert.ok(cfg.sites[site], `${site} 应存在`);
      assert.equal(cfg.sites[site].enabled, true);
    }
  });
});

describe('validateConfig：坏值自动修复并留下 issue', () => {
  test('非法端口回退到默认端口并报告', () => {
    const cfg = { ...defaultConfig(), port: 99999 };
    const issues = validateConfig(cfg);
    assert.equal(cfg.port, defaultConfig().port);
    assert.ok(issues.some((i) => i.includes('port')));
  });

  test('host 写成空串时回退为 127.0.0.1', () => {
    const cfg = { ...defaultConfig(), host: '   ' };
    validateConfig(cfg);
    assert.equal(cfg.host, '127.0.0.1');
  });

  test('apiKey 数组里的空串与重复项被清理', () => {
    const cfg = { ...defaultConfig(), apiKey: ['a', '', 'a', 'b'] };
    validateConfig(cfg);
    assert.deepEqual(cfg.apiKey, ['a', 'b']);
  });

  test('apiKey 类型错误时回退为空串（服务层据此决定不鉴权并告警）', () => {
    const cfg = { ...defaultConfig(), apiKey: 123 };
    validateConfig(cfg);
    assert.equal(cfg.apiKey, '');
  });

  test('stripFields 混入非字符串项时只保留字符串', () => {
    const cfg = { ...defaultConfig(), stripFields: ['temperature', 42, null] };
    validateConfig(cfg);
    assert.deepEqual(cfg.stripFields, ['temperature']);
  });

  test('modelRoutes 指向不存在的站点时移除该路由', () => {
    const cfg = { ...defaultConfig(), modelRoutes: { 'my-model': 'no-such-site/m' } };
    validateConfig(cfg);
    assert.ok(!('my-model' in cfg.modelRoutes));
  });

  test('合法配置不产生任何 issue', () => {
    const cfg = defaultConfig();
    assert.deepEqual(validateConfig(cfg), []);
  });
});