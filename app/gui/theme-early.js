// 页面一打开就套上你选的深色 / 浅色，避免先闪一下白屏。单独成文件：这样页面可以禁止一切内联脚本（更安全）
try { const t = JSON.parse(localStorage.getItem('theme')); if (t === 'dark' || t === 'light') document.documentElement.dataset.theme = t; } catch (e) {}
