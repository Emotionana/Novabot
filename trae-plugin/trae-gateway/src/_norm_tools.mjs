/**
 * tools 归一化：上游 Go 端要求 `tools` 必须是「Tools 对象」数组，
 * 元素是字符串 / null / 残缺对象都会整包 400：
 *   json: cannot unmarshal string into Go struct field Request.tools of type v2.Tools
 * 而一个坏元素会让**整个请求**失败（工具全丢），所以这里逐个修正而不是整包丢弃。
 *
 * 修正规则：
 *   - 元素是字符串        → 视作函数名，补成 { type:'function', function:{ name } }
 *   - 元素是 null/非对象  → 丢弃
 *   - OpenAI 的 {type:'function',function:{name}} → 原样保留
 *   - Anthropic 的 {name, input_schema} → 转成 OpenAI 形状
 *   - tools 整个是 JSON 字符串 → 先 parse 成数组
 */
export function normalizeTools(body) {
  if (typeof body?.tools === 'string') {
    try {
      const parsed = JSON.parse(body.tools);
      if (Array.isArray(parsed)) body.tools = parsed;
      else { delete body.tools; return; }
    } catch {
      delete body.tools;
      return;
    }
  }
  if (!Array.isArray(body?.tools)) {
    if (body?.tools != null) delete body.tools;
    return;
  }

  const out = [];
  for (const t of body.tools) {
    if (typeof t === 'string') {
      const name = t.trim();
      if (name) out.push({ type: 'function', function: { name } });
      continue;
    }
    if (!t || typeof t !== 'object') continue;

    // 已经是 OpenAI 形状
    if (t.type === 'function' || t.function) {
      const fn = t.function && typeof t.function === 'object' ? t.function : {};
      if (!fn.name) continue;
      out.push({ type: 'function', function: fn });
      continue;
    }

    // Anthropic 形状 {name, description, input_schema}
    if (typeof t.name === 'string' && t.name) {
      out.push({
        type: 'function',
        function: {
          name: t.name,
          description: t.description || '',
          parameters: t.input_schema || t.parameters || { type: 'object', properties: {} },
        },
      });
    }
  }
  if (out.length) body.tools = out;
  else delete body.tools;
}
