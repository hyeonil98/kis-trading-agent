/* SSE 프레임 파서.
   /api/ask 는 JSON POST 라서 EventSource(GET 전용)를 못 쓴다. fetch 스트림을 받아
   여기서 `event:` / `data:` 프레임으로 자른다. 조각 경계가 프레임 중간에 걸려도
   다음 조각과 이어 붙여 처리한다. 주석 줄(`: keep-alive`)은 무시한다. */
export function createSSEParser(onEvent) {
  let buf = "";
  return function feed(chunk) {
    buf += chunk.replace(/\r\n/g, "\n");
    let cut;
    while ((cut = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, cut); buf = buf.slice(cut + 2);
      let name = "message"; const data = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith(":")) continue;
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (!data.length) continue;
      let payload;
      try { payload = JSON.parse(data.join("\n")); } catch { payload = data.join("\n"); }
      onEvent(name, payload);
    }
  };
}
