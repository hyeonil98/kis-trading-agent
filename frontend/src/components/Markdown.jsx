import { useMemo } from "react";
import { md } from "../lib/markdown.js";

/** 모델 답변. md() 가 먼저 전부 escape 한 뒤 변환하므로 innerHTML 로 넣어도 된다. */
export default function Markdown({ text, fallback = "" }) {
  const html = useMemo(() => md(text || fallback), [text, fallback]);
  return <div className="md" dangerouslySetInnerHTML={{ __html: html }} />;
}
