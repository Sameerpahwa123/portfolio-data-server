"""Small 'next update' timer for the live pages (http://127.0.0.1:8787). Hidden when the file is opened directly,
because only the live server reloads the page. RELOAD_S must match live_server.RELOAD_S."""

RELOAD_S = 60
STATEMENT_HOURS = (1, 11)  # Dubai time, com.portfolio-mcp.daily

HTML = """<div id="next-update" hidden style="position:fixed;bottom:12px;right:12px;z-index:9;font:12px system-ui;background:#fff;
color:#000;border:1px solid #000;padding:4px 8px;text-align:right;line-height:1.5"></div>
<script>(function(){if(!location.protocol.startsWith('http'))return;
var el=document.getElementById('next-update'),end=Date.now()+%d*1000,hrs=%s;
var hm=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Dubai',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
el.hidden=false;
function t(){var now=Date.now(),s=Math.max(0,Math.ceil((end-now)/1000)),h=+hm.format(now).slice(0,2);
var n=hrs.find(function(x){return x>h});if(n===undefined)n=hrs[0];
el.innerHTML='<b>'+(s?'Next update in '+s+'s':'Updating…')+'</b> ('+hm.format(end)+' Dubai): prices, Capital.com<br>'
+'IBKR trades, cash, fees, dividends: next check '+String(n).padStart(2,'0')+':00 Dubai';}
t();setInterval(t,1000)})();</script>""" % (RELOAD_S, list(STATEMENT_HOURS))
