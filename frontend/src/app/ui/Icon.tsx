import type { CSSProperties } from "react";

const paths: Record<string, string> = {
  overview: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  jobs: "M3 7h18v14H3z M8 7V3h8v4 M3 12h18 M10 12v3h4v-3",
  search: "M21 21l-5-5 M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0",
  resume: "M14 2H5v20h14V7z M14 2v6h5 M8 12h8 M8 16h8",
  answers: "M21 3H3v14h5l4 4 4-4h5z M7 8h10 M7 12h6",
  activity: "M2 12h5l3-8 4 16 3-8h5",
  connections: "M8 3v5 M16 3v5 M6 8h12v3a6 6 0 0 1-12 0z M12 17v5",
  settings: "M4 7h16 M4 17h16 M9 4v6 M15 14v6",
  arrow: "M5 12h14 M13 6l6 6-6 6",
  external: "M7 17 17 7 M7 7h10v10",
  check: "M5 12l4 4L19 6",
  menu: "M4 6h16 M4 12h16 M4 18h16",
  close: "M6 6l12 12 M18 6 6 18",
  play: "m8 4 12 8-12 8z",
  pause: "M8 4v16 M16 4v16",
  cloud: "M6 18a5 5 0 0 1-1-10 7 7 0 0 1 13-2 6 6 0 0 1 0 12z",
  shield: "m12 2 9 4v6c0 5-9 10-9 10S3 17 3 12V6z M8 12l3 3 5-6",
  download: "M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5",
  back: "M19 12H5 M11 6l-6 6 6 6",
  error: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M12 7v6 M12 17h.01",
  pending: "M5 12h14",
  code: "m8 6-6 6 6 6 M16 6l6 6-6 6 M14 3l-4 18",
  chrome: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 8h8 M8.5 14 4.5 7 M14 15.5l-4 5",
};
export default function Icon({ name, className = "", style }: {name: string; className?: string; style?: CSSProperties}) {
  return <svg className={"icon " + className} style={style} width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name] || paths.resume}/></svg>;
}
