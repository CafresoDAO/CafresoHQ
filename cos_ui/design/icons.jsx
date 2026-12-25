/* Daylight's icons (docs/os/DESIGN.md). One weight, one size, one colour:
   24x24, a 1.8 stroke in currentColor, round ends, no fill. Drawn on a 24 grid
   with at least 2.5 of air to the edge, so they sit level beside each other.

     import { Rooms, Play } from '../design/icons.jsx';
     <Rooms />                       24 px, takes the colour of the text around it
     <Play size={16} />              smaller, beside a word
     <Lock title="Locked" />         when the icon is the only thing saying it

   An icon never carries meaning alone: put a word beside it, or give it a title. */
const icon = (name, body) => {
  const Icon = ({ size = 24, title, ...rest }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
         strokeLinecap="round" strokeLinejoin="round" role={title ? 'img' : undefined} aria-hidden={title ? undefined : true}
         focusable="false" style={{ flex: 'none' }} {...rest}>
      {title ? <title>{title}</title> : null}{body}
    </svg>
  );
  Icon.displayName = name;
  return Icon;
};
const p = (...ds) => ds.map((d, i) => <path key={i} d={d} />);

/* ---- the apps on the dock ---- */
export const Home = icon('Home', p('M4 11.2 12 4.5l8 6.7V19a1 1 0 0 1-1 1h-4.2v-5.5H9.2V20H5a1 1 0 0 1-1-1Z'));
export const Work = icon('Work', p('M9 5H6.5A1.5 1.5 0 0 0 5 6.5v12A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5v-12A1.5 1.5 0 0 0 17.5 5H15', 'M9.5 3.5h5a.5.5 0 0 1 .5.5v2a.5.5 0 0 1-.5.5h-5A.5.5 0 0 1 9 6V4a.5.5 0 0 1 .5-.5Z', 'm8.8 13.2 2.2 2.2 4.2-4.4'));
export const Rooms = icon('Rooms', p('M12 3.5 4.5 7.6v8.8L12 20.5l7.5-4.1V7.6Z', 'M4.5 7.6 12 11.8l7.5-4.2', 'M12 11.8v8.7'));
export const Watch = icon('Watch', p('M5 4.5h14A1.5 1.5 0 0 1 20.5 6v9a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 15V6A1.5 1.5 0 0 1 5 4.5Z', 'M8.5 20h7', 'M12 16.5V20', 'm10.5 8 4 2.5-4 2.5Z'));
export const Brains = icon('Brains', p('M12 6.2A2.7 2.7 0 0 0 9.3 3.5 2.8 2.8 0 0 0 6.5 6.3a3.2 3.2 0 0 0-2.2 5.2 3.3 3.3 0 0 0 1.6 5.2 3 3 0 0 0 3 3.8 3.1 3.1 0 0 0 3.1-3.1Z', 'M12 6.2a2.7 2.7 0 0 1 2.7-2.7 2.8 2.8 0 0 1 2.8 2.8 3.2 3.2 0 0 1 2.2 5.2 3.3 3.3 0 0 1-1.6 5.2 3 3 0 0 1-3 3.8 3.1 3.1 0 0 1-3.1-3.1', 'M8.2 10.5a2.6 2.6 0 0 0 2.3 1.6', 'M15.8 10.5a2.6 2.6 0 0 1-2.3 1.6'));
export const Library = icon('Library', p('M4.5 4.5h3.2v15H4.5Z', 'M10 4.5h3.2v15H10Z', 'm15.3 7.3 3-.9 3.2 12.2-3 .9Z'));
export const Online = icon('Online', p('M7.5 18.5a4.2 4.2 0 0 1-.7-8.3 5.6 5.6 0 0 1 10.8-.9 4.4 4.4 0 0 1-.4 9.2', 'M12 20.5v-7.3', 'm9 15.8 3-3 3 3'));
export const Wallets = icon('Wallets', p('M17.5 8V6.2a1.2 1.2 0 0 0-1.5-1.1L5.9 7.4A2.4 2.4 0 0 0 4 9.8', 'M4 9.8V17a2.5 2.5 0 0 0 2.5 2.5h11A2.5 2.5 0 0 0 20 17v-6.5A2.5 2.5 0 0 0 17.5 8h-11A2.5 2.5 0 0 0 4 9.8Z', 'M15.8 13.2h1.4a.8.8 0 0 1 0 1.6h-1.4a.8.8 0 0 1 0-1.6Z'));
export const Trust = icon('Trust', p('M12 3.5 5 6.2v5.3c0 4.3 2.9 7.6 7 9 4.1-1.4 7-4.7 7-9V6.2Z', 'm9 12 2.2 2.2 3.9-4.2'));
export const Computer = icon('Computer', p('M6.5 5h11A1.5 1.5 0 0 1 19 6.5V15H5V6.5A1.5 1.5 0 0 1 6.5 5Z', 'M2.8 15h18.4l-.9 3.2a1.2 1.2 0 0 1-1.1.8H4.8a1.2 1.2 0 0 1-1.1-.8Z'));
export const Office = icon('Office', p('M5 20V6a1.5 1.5 0 0 1 1.5-1.5h7A1.5 1.5 0 0 1 15 6v14', 'M15 10.5h2.5A1.5 1.5 0 0 1 19 12v8', 'M3.2 20h17.6', 'M8.5 8.8h3', 'M8.5 12.3h3', 'M8.5 15.8h3'));

/* ---- what you can do to a job, a room, a screen ---- */
export const Play = icon('Play', p('M8 5.6v12.8a.6.6 0 0 0 .9.5l10-6.4a.6.6 0 0 0 0-1l-10-6.4a.6.6 0 0 0-.9.5Z'));
export const Pause = icon('Pause', p('M8.5 5.5v13', 'M15.5 5.5v13'));
export const Stop = icon('Stop', p('M8.5 6.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-7a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2Z'));
export const Rewind = icon('Rewind', p('M4 12a8 8 0 1 0 2.5-5.8', 'M4 4.2v4.6h4.6', 'M12 8v4.2l2.8 1.6'));
export const Keep = icon('Keep', p('M12 4v9.5', 'm8.2 10 3.8 3.8 3.8-3.8', 'M4.5 14.5V18A1.5 1.5 0 0 0 6 19.5h12a1.5 1.5 0 0 0 1.5-1.5v-3.5'));
export const Trash = icon('Trash', p('M4.5 7h15', 'M9.5 7V5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2', 'm6.5 7 .8 11.2a2 2 0 0 0 2 1.8h5.4a2 2 0 0 0 2-1.8L17.5 7', 'M10 11v5', 'M14 11v5'));
export const Eye = icon('Eye', p('M2.8 12S6.2 5.8 12 5.8 21.2 12 21.2 12 17.8 18.2 12 18.2 2.8 12 2.8 12Z', 'M12 9.2a2.8 2.8 0 1 1 0 5.6 2.8 2.8 0 0 1 0-5.6Z'));
export const Hand = icon('Hand', p('M8 12.5V6.2a1.5 1.5 0 0 1 3 0V11', 'M11 10.8V4.7a1.5 1.5 0 0 1 3 0V11', 'M14 11V6.2a1.5 1.5 0 0 1 3 0v6.3', 'M17 10a1.5 1.5 0 0 1 3 0v4.5a6.5 6.5 0 0 1-6.5 6.5h-1.2a6 6 0 0 1-4.5-2l-3.5-4a1.5 1.5 0 0 1 2.2-2L8 14.5'));
export const Send = icon('Send', p('M20.5 3.5 10.8 13.2', 'M20.5 3.5 14.2 20.2a.5.5 0 0 1-.9 0l-2.5-7-7-2.5a.5.5 0 0 1 0-.9Z'));
export const Copy = icon('Copy', p('M10 8.5h8a1.5 1.5 0 0 1 1.5 1.5v8a1.5 1.5 0 0 1-1.5 1.5h-8A1.5 1.5 0 0 1 8.5 18v-8A1.5 1.5 0 0 1 10 8.5Z', 'M15.5 5.5V5A1.5 1.5 0 0 0 14 3.5H6A1.5 1.5 0 0 0 4.5 5v9A1.5 1.5 0 0 0 6 15.5h.5'));
export const Refresh = icon('Refresh', p('M20 12a8 8 0 0 1-14 5.3', 'M4 12a8 8 0 0 1 14-5.3', 'M18.2 3.2v3.7h-3.7', 'M5.8 20.8v-3.7h3.7'));

/* ---- safety, money, places ---- */
export const Lock = icon('Lock', p('M7 10.5h10a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-5.5a2 2 0 0 1 2-2Z', 'M8 10.5V8a4 4 0 0 1 8 0v2.5', 'M12 14.5v1.8'));
export const Shield = icon('Shield', p('M12 3.5 5 6.2v5.3c0 4.3 2.9 7.6 7 9 4.1-1.4 7-4.7 7-9V6.2Z'));
export const Wallet = Wallets;
export const Coin = icon('Coin', p('M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17Z', 'M14.3 9.3a2.3 2.3 0 0 0-2.1-1.1h-.6a1.9 1.9 0 0 0 0 3.8h.8a1.9 1.9 0 0 1 0 3.8h-.6a2.3 2.3 0 0 1-2.1-1.1', 'M12 6.7v1.5', 'M12 15.8v1.5'));
export const Globe = icon('Globe', p('M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17Z', 'M3.5 12h17', 'M12 3.5c2.3 2.4 3.4 5.2 3.4 8.5s-1.1 6.1-3.4 8.5c-2.3-2.4-3.4-5.2-3.4-8.5s1.1-6.1 3.4-8.5Z'));
export const Chip = icon('Chip', p('M8.5 7h7A1.5 1.5 0 0 1 17 8.5v7a1.5 1.5 0 0 1-1.5 1.5h-7A1.5 1.5 0 0 1 7 15.5v-7A1.5 1.5 0 0 1 8.5 7Z', 'M10 4v3', 'M14 4v3', 'M10 17v3', 'M14 17v3', 'M4 10h3', 'M4 14h3', 'M17 10h3', 'M17 14h3', 'M10.5 10.5h3v3h-3Z'));
export const Door = icon('Door', p('M6.5 20V5.5A1.5 1.5 0 0 1 8 4h8a1.5 1.5 0 0 1 1.5 1.5V20', 'M4 20h16', 'M14 12.2v.1'));
export const Bolt = icon('Bolt', p('M13 3.5 5.5 13.3a.4.4 0 0 0 .3.7H11l-1 6.5 7.5-9.8a.4.4 0 0 0-.3-.7H12Z'));
export const People = icon('People', p('M9 5.5a3 3 0 1 1 0 6 3 3 0 0 1 0-6Z', 'M3.5 19.5a5.5 5.5 0 0 1 11 0', 'M15.5 5.8a3 3 0 0 1 0 5.5', 'M17.5 14.6a5.5 5.5 0 0 1 3 4.9'));
export const Phone = icon('Phone', p('M8.5 3.5h7A1.5 1.5 0 0 1 17 5v14a1.5 1.5 0 0 1-1.5 1.5h-7A1.5 1.5 0 0 1 7 19V5a1.5 1.5 0 0 1 1.5-1.5Z', 'M11 17.5h2'));

/* ---- the small ones every screen needs ---- */
export const Clock = icon('Clock', p('M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17Z', 'M12 7.5V12l3 2'));
export const Check = icon('Check', p('m5 12.5 4.5 4.5L19 7.5'));
export const Cross = icon('Cross', p('m6.5 6.5 11 11', 'm17.5 6.5-11 11'));
export const Search = icon('Search', p('M11 4.5a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13Z', 'm16 16 4 4'));
export const Plus = icon('Plus', p('M12 5v14', 'M5 12h14'));
export const More = icon('More', p('M6 12h.01', 'M12 12h.01', 'M18 12h.01').map((el, i) => <path key={i} d={el.props.d} strokeWidth="2.6" />));
export const Back = icon('Back', p('M19 12H5.5', 'm11 6-6 6 6 6'));
export const Down = icon('Down', p('m6 9.5 6 6 6-6'));
export const Up = icon('Up', p('m6 14.5 6-6 6 6'));
export const Right = icon('Right', p('m9.5 6 6 6-6 6'));
export const Out = icon('Out', p('M14 4.5h5.5V10', 'M19.5 4.5 11 13', 'M18 14v4A1.5 1.5 0 0 1 16.5 19.5h-11A1.5 1.5 0 0 1 4 18V7A1.5 1.5 0 0 1 5.5 5.5H10'));
export const Bell = icon('Bell', p('M6 9.5a6 6 0 1 1 12 0c0 5.5 2.3 6.5 2.3 6.5H3.7S6 15 6 9.5Z', 'M10 19.5a2 2 0 0 0 4 0'));
export const Terminal = icon('Terminal', p('M5.5 5h13a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Z', 'm7.5 9.5 3 2.5-3 2.5', 'M13 14.5h3.5'));
export const File = icon('File', p('M7.5 3.5h6L18 8v11a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 19V5a1.5 1.5 0 0 1 1.5-1.5Z', 'M13.5 3.5V8H18'));
export const Folder = icon('Folder', p('M3.5 7A1.5 1.5 0 0 1 5 5.5h4.2l2 2.5H19a1.5 1.5 0 0 1 1.5 1.5v8A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5Z'));
export const Spark = icon('Spark', p('m12 3.5 1.9 5.1a2.5 2.5 0 0 0 1.5 1.5l5.1 1.9-5.1 1.9a2.5 2.5 0 0 0-1.5 1.5L12 20.5l-1.9-5.1a2.5 2.5 0 0 0-1.5-1.5L3.5 12l5.1-1.9a2.5 2.5 0 0 0 1.5-1.5Z'));
export const Gear = icon('Gear', p('M12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6Z', 'M12 3.5v2.2', 'M12 18.3v2.2', 'M3.5 12h2.2', 'M18.3 12h2.2', 'm6 6 1.6 1.6', 'm16.4 16.4 1.6 1.6', 'm6 18 1.6-1.6', 'm16.4 7.6 1.6-1.6'));
export const Sun = icon('Sun', p('M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8Z', 'M12 3v1.5', 'M12 19.5V21', 'M3 12h1.5', 'M19.5 12H21', 'm5.6 5.6 1.1 1.1', 'm17.3 17.3 1.1 1.1', 'm5.6 18.4 1.1-1.1', 'm17.3 6.7 1.1-1.1'));
export const Moon = icon('Moon', p('M19.5 14.2A8 8 0 0 1 9.8 4.5a8 8 0 1 0 9.7 9.7Z'));

/* ---- how something went: used by Banner, Timeline and corner notes ---- */
export const Info = icon('Info', p('M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17Z', 'M12 11v5', 'M12 8v.1'));
export const Warn = icon('Warn', p('M10.7 4.3 3.2 17.5a1.5 1.5 0 0 0 1.3 2.2h15a1.5 1.5 0 0 0 1.3-2.2L13.3 4.3a1.5 1.5 0 0 0-2.6 0Z', 'M12 9.5v4.5', 'M12 16.8v.1'));
export const Good = icon('Good', p('M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17Z', 'm8.3 12.3 2.5 2.5 4.9-5.1'));
export const Bad = icon('Bad', p('M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17Z', 'm9.2 9.2 5.6 5.6', 'm14.8 9.2-5.6 5.6'));

/* Every icon by name, for the gallery and for anything that picks one from data. */
export const ICONS = {
  Home, Work, Rooms, Watch, Brains, Library, Online, Wallets, Trust, Computer, Office,
  Play, Pause, Stop, Rewind, Keep, Trash, Eye, Hand, Send, Copy, Refresh,
  Lock, Shield, Wallet, Coin, Globe, Chip, Door, Bolt, People, Phone,
  Clock, Check, Cross, Search, Plus, More, Back, Down, Up, Right, Out, Bell, Terminal, File, Folder, Spark, Gear, Sun, Moon,
  Info, Warn, Good, Bad,
};
