'use strict';
async function update(){try{const response=await fetch('/api/status');const data=await response.json();const body=document.getElementById('nodes');body.replaceChildren();for(const nodes of Object.values(data))for(const n of nodes){const tr=document.createElement('tr');for(const value of [n.node_id,n.healthy?'Disponível':'Indisponível',n.requests,n.websockets,n.active]){const td=document.createElement('td');td.textContent=value;tr.append(td);}body.append(tr);}}catch(e){document.getElementById('diagnostic-error').textContent=e.message;}}
update();setInterval(update,2000);
