/* The welcome window's only door into the app: a handful of named actions,
   no Node, no arbitrary IPC, no arbitrary URLs (main.js keeps the list). */
'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('cafreso', {
  state: () => ipcRenderer.invoke('welcome:state'),
  brains: () => ipcRenderer.invoke('welcome:brains'),
  setOpenAtLogin: on => ipcRenderer.invoke('welcome:open-at-login', !!on),
  addToMenu: () => ipcRenderer.invoke('welcome:add-to-menu'),
  open: key => ipcRenderer.invoke('welcome:open', String(key)),
  finish: () => ipcRenderer.invoke('welcome:finish'),
});
