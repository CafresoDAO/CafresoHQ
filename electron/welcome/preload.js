/* The welcome window's only door into the app: a handful of named actions,
   no Node, no arbitrary IPC, no URLs. */
'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('cafreso', {
  state: () => ipcRenderer.invoke('welcome:state'),
  setOpenAtLogin: on => ipcRenderer.invoke('welcome:open-at-login', !!on),
  addToMenu: () => ipcRenderer.invoke('welcome:add-to-menu'),
  openHosted: () => ipcRenderer.invoke('welcome:hosted'),
  finish: () => ipcRenderer.invoke('welcome:finish'),
});
