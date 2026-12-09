// 协议转换核心：上游请求体归一 + 流帧分类/聚合。
// 这两块出过的 bug 全是静默的（上游不报错，只是回答不对），所以必须有回归覆盖。
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { prepareBody, classifyFrame, aggregateFrames } from '../src/upstream.mjs';

const cfg = (over = {}) => ({
  defaultSystemPrompt: 'SYS',
  stripFields: [],
  ...over,
});

describe('prepareBody：上游请求体归一', () => {
  test('stream 一律强制为 true（上游只支持流式）', () => {
    assert.equal(prepareBody(cfg(), { messages: [] }).stream, true);
    assert.equal(prepareBody(cfg(), { messages: [], stream: false }).stream, true);
  });

  test('首条不是 system 时补上默认 system（国际版硬性要求）', () => {
    const out = prepareBody(cfg(), { messages: [{ role: 'user', content: 'hi' }] });
    assert.equal(out.messages[0].role, 'system');
    assert.equal(out.messages[0].content, 'SYS');
    assert.equal(out.messages[1].content, 'hi');
  });

  test('首条已是 system 时不重复插入', () => {
    const out = prepareBody(cfg({ defaultSystemPrompt: 'SYS' }), {
      messages: [{ role: 'system', content: 'mine' }, { role: 'user', content: 'hi' }],
    });
    assert.equal(out.messages.filter((m) => m.role === 'system').length, 1);
    assert.equal(out.messages[0].content, 'mine');
  });

  test('developer 角色改写为 system（上游白名单里没有 developer）', () => {
    const out = prepareBody(cfg(), {
      messages: [{ role: 'developer', content: 'x' }, { role: 'user', content: 'hi' }],
    });
    assert.equal(out.messages[0].role, 'system');
  });

  test('stripFields 指定的字段被剔除', () => {
    const out = prepareBody(cfg({ stripFields: ['temperature', 'top_p'] }), {
      messages: [],
      temperature: 0.7,
      top_p: 0.9,
      max_tokens: 10,
    });
    assert.ok(!('temperature' in out));
    assert.ok(!('top_p' in out));
    assert.equal(out.max_tokens, 10);
  });

  test('tool_choice 对象形式被压成上游认识的字符串', () => {
    const out = prepareBody(cfg(), {
      messages: [],
      tool_choice: { type: 'function', function: { name: 'get_weather' } },
    });
    assert.equal(out.tool_choice, 'get_weather');
  });

  test('tool_choice 为 none 时连 tools 一起丢掉', () => {
    const out = prepareBody(cfg(), {
      messages: [],
      tools: [{ type: 'function', function: { name: 'f' } }],
      tool_choice: 'none',
    });
    assert.ok(!('tool_choice' in out));
    assert.ok(!('tools' in out));
  });

  test('不可识别的 tool_choice 直接删掉，不会让上游 400', () => {
    const out = prepareBody(cfg(), { messages: [], tool_choice: { type: 'weird' } });
    assert.ok(!('tool_choice' in out));
  });

  test('入参不被就地改写（纯函数）', () => {
    const src = { messages: [{ role: 'user', content: 'hi' }] };
    prepareBody(cfg(), src);
    assert.equal(src.messages.length, 1);
    assert.equal(src.stream, undefined);
  });
});

describe('classifyFrame：流帧分类', () => {
  test('正常 chunk', () => {
    const r = classifyFrame(JSON.stringify({ choices: [{ delta: { content: 'a' } }] }));
    assert.equal(r.kind, 'chunk');
  });

  test('上游错误帧（带 code）被识别为 error', () => {
    const r = classifyFrame(JSON.stringify({ code: 400, msg: 'Illegal API invocation' }));
    assert.equal(r.kind, 'error');
    assert.equal(r.code, 400);
    assert.match(r.message, /Illegal API/);
  });

  test('非 JSON（如心跳、[DONE]）视为垃圾帧而非崩溃', () => {
    assert.equal(classifyFrame('[DONE]').kind, 'garbage');
    assert.equal(classifyFrame('').kind, 'garbage');
  });
});

describe('aggregateFrames：流聚合为完整回复', () => {
  const frames = (list) => (async function* () { for (const f of list) yield f; })();

  test('拼接多个 delta 的 content 与 reasoning', async () => {
    const out = await aggregateFrames(frames([
      JSON.stringify({ id: 'c1', model: 'm', choices: [{ delta: { role: 'assistant', content: '你' } }] }),
      JSON.stringify({ choices: [{ delta: { content: '好', reasoning_content: '想' } }] }),
      JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] }),
    ]));
    assert.equal(out.content, '你好');
    assert.equal(out.reasoning, '想');
    assert.equal(out.finishReason, 'stop');
    assert.equal(out.frames, 3);
    assert.equal(out.id, 'c1');
  });

  test('工具调用分片按 index 合并', async () => {
    const out = await aggregateFrames(frames([
      JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, id: 't1', function: { name: 'f', arguments: '{"a"' } }] } }] }),
      JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: ':1}' } }] } }] }),
    ]));
    assert.equal(out.toolCallList.length, 1);
    assert.equal(out.toolCallList[0].function.arguments, '{"a":1}');
  });

  test('错误帧直接抛错，不返回半截内容', async () => {
    await assert.rejects(
      () => aggregateFrames(frames([JSON.stringify({ code: 500, msg: 'boom' })])),
      /boom/,
    );
  });
});