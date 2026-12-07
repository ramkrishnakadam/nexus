(function () {
  var pref = localStorage.getItem('nexus.theme') || 'system';
  var dark = pref === 'dark' || (pref === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function (e) {
    if ((localStorage.getItem('nexus.theme') || 'system') === 'system')
      document.documentElement.dataset.theme = e.matches ? 'dark' : 'light';
  });
})();
