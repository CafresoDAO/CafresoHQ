/* The shell's own line icons: 24x24, currentColor, 1.8 wide, no fill. */
const I = ({ size = 20, children, ...rest }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
       strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...rest}>{children}</svg>
);
export const BellIcon = (p) => <I {...p}><path d="M6 9a6 6 0 1 1 12 0c0 6 2.5 7 2.5 7h-17S6 15 6 9Z" /><path d="M10 20a2 2 0 0 0 4 0" /></I>;
export const SearchIcon = (p) => <I {...p}><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></I>;
export const GridIcon = (p) => <I {...p}><rect x="4" y="4" width="6.5" height="6.5" rx="1.5" /><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5" /><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5" /><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5" /></I>;
export const TileIcon = (p) => <I {...p}><rect x="3.5" y="4.5" width="17" height="15" rx="2.5" /><path d="M12 4.5v15M12 12h8.5" /></I>;
export const GearIcon = (p) => <I {...p}><path d="M4 7h9M17 7h3M4 17h3M11 17h9" /><circle cx="15" cy="7" r="2.2" /><circle cx="9" cy="17" r="2.2" /></I>;
export const SunIcon = (p) => <I {...p}><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.2 5.2 7 7M17 17l1.8 1.8M18.8 5.2 17 7M7 17l-1.8 1.8" /></I>;
export const MoonIcon = (p) => <I {...p}><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z" /></I>;
export const AutoIcon = (p) => <I {...p}><circle cx="12" cy="12" r="8.5" /><path d="M12 3.5v17" /><path d="M12 7.5 16.5 12 12 16.5" /></I>;
export const MinIcon = (p) => <I size={14} {...p}><path d="M5 18h14" /></I>;
export const MaxIcon = (p) => <I size={14} {...p}><rect x="5" y="5" width="14" height="14" rx="2.5" /></I>;
export const RestoreIcon = (p) => <I size={14} {...p}><rect x="4.5" y="8.5" width="11" height="11" rx="2" /><path d="M8.5 8.5v-2a2 2 0 0 1 2-2h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-2" /></I>;
export const CloseIcon = (p) => <I size={14} {...p}><path d="m6 6 12 12M18 6 6 18" /></I>;
export const MoreIcon = (p) => <I {...p}><circle cx="5.5" cy="12" r="1.2" /><circle cx="12" cy="12" r="1.2" /><circle cx="18.5" cy="12" r="1.2" /></I>;
export const SendIcon = (p) => <I {...p}><path d="M5 12h13M13 6.5l5.5 5.5-5.5 5.5" /></I>;
export const BackIcon = (p) => <I {...p}><path d="M19 12H6M11 6.5 5.5 12l5.5 5.5" /></I>;
export const RoomIcon = (p) => <I {...p}><path d="M4.5 20V6a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v14" /><path d="M3 20h18" /><path d="M10 20v-8.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1V20" /><path d="M13 15.5h.01" /></I>;
export const DoorIcon = (p) => <I {...p}><path d="M6.5 20.5v-15a2 2 0 0 1 2-2h7a2 2 0 0 1 2 2v15" /><path d="M4 20.5h16" /><path d="M14 12.5h.01" /></I>;
export const TalkIcon = (p) => <I {...p}><path d="M5 5.5h14a1.5 1.5 0 0 1 1.5 1.5v8a1.5 1.5 0 0 1-1.5 1.5h-6l-4.5 3.5v-3.5H5A1.5 1.5 0 0 1 3.5 15V7A1.5 1.5 0 0 1 5 5.5Z" /><path d="M8 10h8M8 13h5" /></I>;
export const ClockIcon = (p) => <I {...p}><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></I>;
export const DeskIcon = (p) => <I {...p}><rect x="3.5" y="5" width="17" height="11.5" rx="2" /><path d="M9 20h6M12 16.5V20" /></I>;
export const OutIcon = (p) => <I {...p}><path d="M13.5 5H19v5.5M19 5l-8 8" /><path d="M18 14v3.5a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 17.5v-10A1.5 1.5 0 0 1 6.5 6H10" /></I>;
export const OfficeIcon = (p) => <I size={24} {...p}><path d="M4 20V8.5l5-3v3l5-3v3l5-3V20Z" /><path d="M8 20v-4h3v4M14.5 13.5h.01M14.5 16.5h.01M8.5 12.5h.01" /></I>;
/* What kind of door it is, in a picture. */
const DOOR_PATHS = {
  keep: <><path d="M5 5.5h9l5 5v8a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-12a1 1 0 0 1 1-1Z" /><path d="m8.5 13.5 2.5 2.5 4.5-5" /></>,
  publish: <><circle cx="12" cy="12" r="8.5" /><path d="M3.5 12h17M12 3.5c2.5 2.6 2.5 14.4 0 17M12 3.5c-2.5 2.6-2.5 14.4 0 17" /></>,
  send: <><path d="m20.5 4-9 16-2.5-7-6-3Z" /><path d="m20.5 4-11.5 9" /></>,
  spend: <><circle cx="12" cy="12" r="8.5" /><path d="M14.8 9.2c-.5-1-1.5-1.5-2.8-1.5-1.6 0-2.8.8-2.8 2.1 0 3 5.8 1.2 5.8 4.3 0 1.3-1.3 2.2-3 2.2-1.4 0-2.5-.6-3-1.7M12 6v1.7M12 16.3V18" /></>,
  install: <><rect x="3.5" y="5" width="17" height="11.5" rx="2" /><path d="M9 20h6M12 8v5.5M9.5 11l2.5 2.5 2.5-2.5" /></>,
  reach: <><path d="M4 10a12 12 0 0 1 16 0M7 13.5a7.5 7.5 0 0 1 10 0" /><circle cx="12" cy="17.5" r="1.2" /></>,
  share: <><circle cx="6.5" cy="12" r="2.5" /><circle cx="17.5" cy="6" r="2.5" /><circle cx="17.5" cy="18" r="2.5" /><path d="m8.8 10.9 6.5-3.7M8.8 13.1l6.5 3.7" /></>,
  takeover: <><path d="M8 12.5V6.2a1.5 1.5 0 0 1 3 0V11M11 10.5V5a1.5 1.5 0 0 1 3 0v5.5M14 10.5V6.5a1.5 1.5 0 0 1 3 0V14c0 3.5-2 6.5-5.5 6.5-2.5 0-3.8-1-5-3L4 14.5c-.7-1.2.800-2.3 1.8-1.3L8 15" /></>,
};
export const DoorKindIcon = ({ kind, ...p }) => <I {...p}>{DOOR_PATHS[kind] || DOOR_PATHS.keep}</I>;
/* An app with no icon of its own gets its first letter on a tile. */
export const LetterIcon = ({ name }) => (
  <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5" fill="none" stroke="currentColor" strokeWidth="1.8" />
    <text x="12" y="16.2" textAnchor="middle" fontSize="11" fontWeight="700" fill="currentColor" fontFamily="inherit">{String(name || '?').charAt(0).toUpperCase()}</text></svg>
);
export const Mark = ({ size = 18 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
    <rect x="2" y="2" width="20" height="20" rx="6" fill="var(--accent)" />
    <path d="M8 17.5V9a1.5 1.5 0 0 1 1.5-1.5h5A1.5 1.5 0 0 1 16 9v8.5M6.5 17.5h11" fill="none" stroke="var(--accent-ink)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    <circle cx="13.3" cy="13" r=".9" fill="var(--accent-ink)" />
  </svg>
);
