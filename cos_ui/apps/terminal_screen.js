/* The terminal's screen (xterm), built as a file of its own and fetched the
   first time a terminal is opened. See build_terminal.jsx. */
import { Terminal } from 'xterm';
import { FitAddon } from 'xterm-addon-fit';
import 'xterm/css/xterm.css';

window.CafresoTerminal = { Terminal, FitAddon };
