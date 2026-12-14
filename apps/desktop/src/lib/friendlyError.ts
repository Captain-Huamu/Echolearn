/** 把技术性报错映射成普通用户看得懂的话（不匹配则原样返回）。 */

export function friendlyError(msg: string): string {
  const m = msg || "";
  if (/未配置.*api[_-]?key|大模型未配置|api[_-]?key.*(未配置|为空)|请.*填写.*(api|key)/i.test(m))
    return "尚未配置 AI 的 API Key，请到「设置」页填写（如 DeepSeek Key）";
  if (/429|usage limit|rate limit|限流|配额|额度/i.test(m))
    return "AI 额度用尽或触发限流，请稍后重试，或更换 API Key";
  if (/getaddrinfo|ENOTFOUND|SSL|handshake|timeout|timed out|Connect|10054|不可达|网络/i.test(m))
    return "网络不可达，请检查网络后重试";
  if (/invalid model|模型.*无效|unknown model|model.*not/i.test(m))
    return "模型名无效，请到「设置」页检查模型配置";
  if (/并发冲突|进行中|in-flight/i.test(m))
    return "该操作正在进行中，请稍后重试";
  return m;
}
