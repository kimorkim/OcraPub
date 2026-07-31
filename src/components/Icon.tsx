import type { ReactNode } from "react";

export type IconName =
  | "convert"
  | "history"
  | "settings"
  | "add"
  | "play"
  | "file"
  | "folder"
  | "retry"
  | "trash";

type IconProps = { name: IconName; size?: number };

export default function Icon({ name, size = 20 }: IconProps) {
  let paths: ReactNode = null;

  switch (name) {
    case "convert":
      paths = <path d="M7 7h11m0 0-3-3m3 3-3 3M17 17H6m0 0 3 3m-3-3 3-3" />;
      break;
    case "history":
      paths = (
        <>
          <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
          <path d="M3 4v4h4M12 7v5l3 2" />
        </>
      );
      break;
    case "settings":
      paths = (
        <>
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H3v-4h.1a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1A1.7 1.7 0 0 0 9 4.6a1.7 1.7 0 0 0 1-1.6v-.2h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1Z" />
        </>
      );
      break;
    case "add":
      paths = <path d="M12 5v14M5 12h14" />;
      break;
    case "play":
      paths = <path d="m8 5 11 7-11 7V5Z" />;
      break;
    case "file":
      paths = (
        <>
          <path d="M6 2h8l4 4v16H6V2Z" />
          <path d="M14 2v5h5" />
        </>
      );
      break;
    case "folder":
      paths = <path d="M3 5h7l2 2h9v12H3V5Z" />;
      break;
    case "retry":
      paths = (
        <>
          <path d="M20 7v5h-5" />
          <path d="M19 12a7 7 0 1 0-2 5" />
        </>
      );
      break;
    case "trash":
      paths = (
        <>
          <path d="M4 7h16M9 7V4h6v3M7 7l1 14h8l1-14" />
          <path d="M10 11v6M14 11v6" />
        </>
      );
      break;
  }

  return (
    <svg
      aria-hidden="true"
      focusable="false"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths}
    </svg>
  );
}
