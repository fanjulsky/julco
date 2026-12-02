/* Learning memory belongs to JUL.CO. This module never calls a model API. */
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  if (!el('assistantPanel')) return;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const kinds = {preference:'Cara penjelasan',progress:'Progres belajar',difficulty:'Masih perlu dilatih',correction:'Koreksi tutor'};
  let memory = {enabled:true, entries:[], conversations:[], conversation_id:null};
  let currentId, legacy = false, latest = null, loading = null, editId = null, activeSend = null, historyVersion=0;
  let pendingCompletion = null;
  try { pendingCompletion = JSON.parse(localStorage.getItem('julco.tutor.unsaved') || 'null'); } catch {}
  const pendingBridge = new Map();
  async function request(path='', method='GET', body) {
    const response = await fetch('/api/tutor-memory'+path, {method, headers:{'Content-Type':'application/json'}, ...(body===undefined?{}:{body:JSON.stringify(body)})});
    if (response.status===204) return null;
    const data = await response.json().catch(()=>({}));
    if (!response.ok) throw new Error(typeof data.detail==='string'?data.detail:'Belum berhasil disimpan. Coba lagi.');
    return data;
  }
  function bridge(action, payload={}, onProgress) {
    const id=crypto.randomUUID();
    const promise=new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{pendingBridge.delete(id);reject(new Error(action==='send'?'Jawaban belum diterima. Periksa tab DeepSeek sebelum mengirim ulang.':'Ekstensi JUL.CO belum terhubung. Buka panduan sambungan.'));},action==='send'?275000:5000);
      pendingBridge.set(id,{resolve,reject,timer,onProgress});
      window.postMessage({source:'julco-tutor',id,action,payload},location.origin);
    });
    return {id,promise};
  }
  window.addEventListener('message',event=>{
    if(event.source!==window || event.origin!==location.origin || event.data?.source!=='julco-extension') return;
    const data=event.data, pending=pendingBridge.get(data.id); if(!pending)return;
    if(data.event==='progress'){pending.onProgress?.(String(data.text||''),typeof data.preview==='string'?data.preview.slice(0,16000):undefined);return;}
    clearTimeout(pending.timer);pendingBridge.delete(data.id);
    if(data.ok)pending.resolve(data.result);else pending.reject(new Error(String(data.error||'Penghubung terputus.')));
  });
  const bar=document.createElement('div');bar.className='tutor-bar';
  bar.innerHTML=`<div class="tutor-bar-row"><select id="tutorConversation" aria-label="Percakapan tutor"></select><button id="tutorNew" type="button">+ Baru</button></div>
    <div class="tutor-bar-row"><p id="tutorConnection" role="status">DeepSeek web · memeriksa sambungan…</p><button id="tutorSetup" type="button">Sambungan</button></div>
    <details id="tutorLastContext" hidden><summary>Memori yang dipakai pada pesan terakhir</summary><div id="tutorContextList" class="tutor-prompt-preview"></div></details>
    <button id="tutorRecover" type="button" hidden>Simpan jawaban yang belum tersimpan</button><button id="tutorBackupReply" type="button" hidden>Unduh cadangan jawaban</button><button id="tutorDiscardReply" type="button" hidden>Lanjut tanpa menyimpan jawaban</button><button id="tutorOrphan" type="button" hidden>Batalkan pengiriman yang terputus</button><button id="tutorCancel" type="button" hidden>Batalkan menunggu</button> <button id="tutorLook" type="button" hidden>Lihat di DeepSeek ↗</button>`;
  el('assistantMessages').before(bar);
  const dialog=document.createElement('dialog');dialog.className='tutor-dialog tutor-memory-dialog';dialog.setAttribute('aria-labelledby','tutorMemoryTitle');
  dialog.innerHTML=`<header><div><h2 id="tutorMemoryTitle">Yang tutor ingat</h2><p>Catatan belajar lo, bisa diperbaiki kapan saja.</p></div><button type="button" data-close aria-label="Tutup memori">×</button></header>
    <label class="tutor-switch"><input id="tutorMemoryEnabled" type="checkbox" checked> Gunakan memori di percakapan</label>
    <p class="tutor-hint">Disimpan di laptop. Catatan yang relevan ikut dikirim ke DeepSeek saat lo bertanya. Mematikan atau menghapus di sini tidak menghapus salinan yang sudah terkirim ke DeepSeek.</p>
    <div id="tutorMemoryList" class="tutor-memory-list"></div>
    <form id="tutorMemoryForm" class="tutor-memory-form"><h3 id="tutorMemoryFormTitle">Tambahkan yang perlu diingat</h3>
    <div class="tutor-memory-pair"><label>Jenis catatan<select id="tutorMemoryKind">${Object.entries(kinds).map(([key,label])=>`<option value="${key}">${label}</option>`).join('')}</select></label><label>Materi / topik (opsional)<input id="tutorMemoryTopic" maxlength="180" placeholder="Misalnya: Robotika"></label></div>
    <label>Isi catatan<textarea id="tutorMemoryContent" maxlength="2000" required placeholder="Misalnya: jelaskan pakai contoh benda dulu, baru rumus."></textarea></label>
    <label>Rujukan / bukti <span id="tutorSourceHint">(opsional)</span><input id="tutorMemorySource" maxlength="1000" placeholder="Judul sumber, halaman, atau hasil latihan"></label>
    <p class="tutor-hint">Koreksi tutor perlu rujukan. Usulan dari tutor baru dipakai setelah lo simpan; progres belum berarti penguasaan teruji.</p>
    <p id="tutorMemoryError" class="tutor-error" role="alert"></p><footer><button type="submit" class="primary-button" id="tutorMemorySave">Simpan memori</button><button type="button" class="ghost-button" id="tutorMemoryReset" hidden>Batal edit</button><a href="/api/tutor-memory/export" download>Unduh catatan & obrolan</a></footer></form>`;
  document.body.append(dialog);
  const setup=document.createElement('dialog');setup.className='tutor-dialog';setup.setAttribute('aria-labelledby','tutorSetupTitle');
  setup.innerHTML=`<header><div><h2 id="tutorSetupTitle">Sambungkan DeepSeek</h2><p>Pasang sekali di Chrome yang biasa lo pakai.</p></div><button type="button" data-close aria-label="Tutup panduan sambungan">×</button></header>
    <ol><li>Buka <strong>chrome://extensions</strong>, aktifkan <strong>Developer mode</strong>.</li><li>Pilih <strong>Load unpacked / Muat yang belum dikemas</strong>, lalu pilih folder ini:<p class="tutor-prompt-preview">C:\\Users\\Fanjulsky\\Downloads\\JUL.CO-System\\Project\\app\\static\\deepseek-extension</p></li><li>Muat ulang JUL.CO di Chrome yang sama. Login DeepSeek jika diminta.</li></ol>
    <p>Setelah tersambung, ketik dan terima jawaban langsung di panel Tutor ini. Tab DeepSeek khusus JUL.CO tetap terbuka di belakang.</p>
    <p class="tutor-hint">Penghubung ini masih percobaan dan bukan integrasi resmi DeepSeek. Perubahan halaman, batas layanan, atau permintaan login bisa menghentikannya. Penghubung tidak melewati verifikasi situs. Lampiran berkas langsung belum didukung; teks halaman PDF yang terbaca bisa disertakan dari Materi Saya.</p>
    <p id="tutorSetupStatus" role="status"></p><footer><button type="button" class="primary-button" id="tutorCheck">Cek sambungan</button><button type="button" class="ghost-button" id="tutorOpenDeepseek">Buka tab DeepSeek</button></footer>`;
  document.body.append(setup);
  for(const item of [dialog,setup])item.addEventListener('click',event=>{if(event.target.closest('[data-close]'))item.close();});
  function connection(text,ready=false){const status=el('tutorConnection');if(status.textContent!==text)status.textContent=text;status.dataset.ready=String(ready);}
  function turnProgress(text,preview){
    if(!activeSend || activeSend.cancelled)return;
    if(text)connection(text);
    const bubble=el('assistantLoading');if(!bubble)return;
    if(!preview)return;
    const list=el('assistantMessages'), follow=list.scrollHeight-list.scrollTop-list.clientHeight<70;
    let copy=bubble.querySelector('.assistant-message-copy');
    if(!copy){
      copy=document.createElement('div');copy.className='assistant-message-copy';
      bubble.removeAttribute('role');bubble.setAttribute('aria-live','off');
      bubble.classList.remove('assistant-loading');bubble.replaceChildren(copy);
    }
    if(copy.textContent===preview)return;
    copy.textContent=preview;
    if(follow)list.scrollTop=list.scrollHeight;
  }
  async function checkConnection(){
    try{const result=await bridge('status',{conversation_id:currentId||undefined}).promise;const text=result.connected?'DeepSeek web · siap':(result.message||'Ekstensi siap · tab DeepSeek akan dibuka saat mengirim');if(!activeSend)connection(text,!!result.connected);el('tutorSetupStatus').textContent=text;return result;}
    catch(error){if(!activeSend)connection('DeepSeek web · belum tersambung');el('tutorSetupStatus').textContent=error.message;return null;}
  }
  function renderMemory(){
    el('tutorMemoryEnabled').checked=memory.enabled;
    const suggested=memory.entries.filter(e=>e.status==='suggested').length;
    el('tutorMemoryButton').textContent=suggested?`Memori · ${suggested} usulan`:'Memori';
    el('tutorMemoryList').innerHTML=memory.entries.length?memory.entries.slice().sort((a,b)=>(a.status==='suggested'?-1:1)-(b.status==='suggested'?-1:1)).map(entry=>`<article class="tutor-memory-card ${entry.status==='suggested'?'is-suggested':''}"><small>${esc(kinds[entry.kind])}${entry.topic?' · '+esc(entry.topic):''}${entry.status==='suggested'?' · Usulan tutor':''}</small><p>${esc(entry.content)}</p>${entry.source?`<small>Rujukan: ${esc(entry.source)}</small>`:''}<div class="tutor-memory-actions">${entry.status==='suggested'?`<button type="button" data-memory-accept="${entry.id}">Simpan usulan</button>`:''}<button type="button" data-memory-edit="${entry.id}">Edit</button><button type="button" data-memory-delete="${entry.id}">${entry.status==='suggested'?'Abaikan':'Hapus'}</button></div></article>`).join(''):'<p class="tutor-hint">Belum ada memori. Tambahkan cara penjelasan yang nyaman buat lo, atau tinjau usulan setelah ngobrol.</p>';
  }
  function renderConversations(){
    const select=el('tutorConversation');
    select.innerHTML=(memory.conversations.length?'':'<option value="">Obrolan baru</option>')+memory.conversations.map(c=>`<option value="${c.id}">${esc(c.title)}</option>`).join('')+'<option value="legacy">Riwayat tutor lama</option>';
    select.value=legacy?'legacy':(currentId||'');
  }
  async function loadMemory(){memory=await request();if(currentId===undefined)currentId=memory.conversation_id;renderMemory();renderConversations();}
  let orphaned=[];
  async function checkPending(){
    const result=await request('/pending'+(currentId?'?conversation_id='+encodeURIComponent(currentId):''));
    orphaned=result.turns.filter(t=>t.turn_id!==pendingCompletion?.turn_id);
    el('tutorOrphan').hidden=!orphaned.length;
  }
  function drawHistory(messages){
    el('assistantMessages').replaceChildren();latest=null;state.lastAssistantMessageId=null;el('assistantExport').disabled=true;
    if(!messages.length)addAssistantMessage('system','Mau bahas apa? Pilih materi sendiri atau langsung tulis pertanyaan.');
    for(const message of messages){
      addAssistantMessage(message.role,message.content,message.metadata?.sources||[],legacy?message.id:null,legacy?message.metadata?.provider:null);
      if(!legacy&&message.role==='assistant'){
        latest=message;const badge=document.createElement('small');badge.className='tutor-message-meta';badge.textContent='DeepSeek web';el('assistantMessages').lastElementChild.append(badge);
      }
    }
    if(latest)el('assistantExport').disabled=false;
    el('assistantMessages').scrollTop=el('assistantMessages').scrollHeight;
  }
  async function refreshHistory(){
    if(state.assistantBusy)return;
    const version=++historyVersion;
    const job=(async()=>{try{await loadMemory();const selected=currentId,showLegacy=legacy;const data=showLegacy?{messages:state.assistantHistory}:await request('/history'+(selected?'?conversation_id='+encodeURIComponent(selected):''));if(!state.assistantBusy&&version===historyVersion&&selected===currentId&&showLegacy===legacy){drawHistory(data.messages);await checkPending();}}catch(error){if(version===historyVersion)connection(error.message);}finally{if(version===historyVersion)loading=null;}})();loading=job;return job;
  }
  function resetForm(){editId=null;el('tutorMemoryForm').reset();el('tutorMemoryFormTitle').textContent='Tambahkan yang perlu diingat';el('tutorMemoryReset').hidden=true;el('tutorMemoryError').textContent='';sourceRequired();}
  function sourceRequired(){const required=el('tutorMemoryKind').value==='correction';el('tutorMemorySource').required=required;el('tutorSourceHint').textContent=required?'(wajib untuk koreksi)':'(opsional)';}
  function editEntry(id){const entry=memory.entries.find(e=>e.id===id);if(!entry)return;editId=id;el('tutorMemoryKind').value=entry.kind;el('tutorMemoryContent').value=entry.content;el('tutorMemoryTopic').value=entry.topic;el('tutorMemorySource').value=entry.source;el('tutorMemoryFormTitle').textContent='Perbaiki catatan';el('tutorMemoryReset').hidden=false;sourceRequired();el('tutorMemoryContent').focus();}
  el('tutorMemoryButton').onclick=async()=>{dialog.showModal();try{await loadMemory();}catch(error){el('tutorMemoryError').textContent=error.message;}};
  el('tutorMemoryKind').onchange=sourceRequired;el('tutorMemoryReset').onclick=resetForm;
  el('tutorMemoryForm').onsubmit=async event=>{
    event.preventDefault();const save=el('tutorMemorySave');save.disabled=true;el('tutorMemoryError').textContent='';
    if(pendingCompletion){el('tutorMemoryError').textContent='Simpan atau unduh jawaban yang tertunda dulu sebelum mengubah memori.';save.disabled=false;return;}
    try{await request(editId?'/entries/'+editId:'/entries',editId?'PATCH':'POST',{kind:el('tutorMemoryKind').value,content:el('tutorMemoryContent').value,topic:el('tutorMemoryTopic').value,source:el('tutorMemorySource').value,status:'active'});resetForm();await loadMemory();showToast('Memori tersimpan.');}
    catch(error){el('tutorMemoryError').textContent=error.message;}finally{save.disabled=false;}
  };
  el('tutorMemoryList').onclick=async event=>{
    const button=event.target.closest('button');if(!button)return;
    if(pendingCompletion){el('tutorMemoryError').textContent='Selesaikan penyimpanan jawaban tertunda dulu sebelum mengubah memori.';return;}
    if(button.dataset.memoryEdit)return editEntry(button.dataset.memoryEdit);
    button.disabled=true;el('tutorMemoryError').textContent='';
    try{if(button.dataset.memoryAccept){const entry=memory.entries.find(e=>e.id===button.dataset.memoryAccept);if(entry.kind==='correction'&&!entry.source){editEntry(entry.id);throw new Error('Tambahkan rujukan sebelum menyimpan koreksi ini.');}await request('/entries/'+entry.id,'PATCH',{status:'active'});}
      if(button.dataset.memoryDelete)await request('/entries/'+button.dataset.memoryDelete,'DELETE');await loadMemory();}
    catch(error){el('tutorMemoryError').textContent=error.message;}finally{button.disabled=false;}
  };
  el('tutorMemoryEnabled').onchange=async event=>{const box=event.target;if(pendingCompletion){box.checked=memory.enabled;el('tutorMemoryError').textContent='Selesaikan penyimpanan jawaban tertunda dulu.';return;}box.disabled=true;try{await request('/preferences','PATCH',{enabled:box.checked});await loadMemory();}catch(error){box.checked=memory.enabled;el('tutorMemoryError').textContent=error.message;}finally{box.disabled=false;}};
  el('tutorSetup').onclick=()=>{setup.showModal();checkConnection();};
  el('tutorCheck').onclick=checkConnection;
  el('tutorOpenDeepseek').onclick=async()=>{try{await bridge('open',{conversation_id:currentId||undefined}).promise;await checkConnection();}catch(error){el('tutorSetupStatus').textContent=error.message;}};
  el('tutorConversation').onchange=async event=>{legacy=event.target.value==='legacy';if(!legacy){currentId=event.target.value||null;await request('/preferences','PATCH',{conversation_id:currentId}).catch(e=>showToast(e.message));}await refreshHistory();};
  el('tutorNew').onclick=async()=>{try{const c=await request('/conversations','POST',{});currentId=c.id;legacy=false;await refreshHistory();}catch(error){showToast(error.message);}};
  function rememberUnstored(value){pendingCompletion=value;try{if(value)localStorage.setItem('julco.tutor.unsaved',JSON.stringify(value));else localStorage.removeItem('julco.tutor.unsaved');}catch{}for(const id of ['tutorRecover','tutorBackupReply','tutorDiscardReply'])el(id).hidden=!value;}
  async function finishReply(payload){const result=await request('/complete','POST',payload);currentId=result.conversation_id;legacy=false;rememberUnstored(null);if(result.suggestions?.length)showToast(`${result.suggestions.length} usulan memori menunggu di tombol Memori.`);return result;}
  rememberUnstored(pendingCompletion);
  el('tutorRecover').onclick=async()=>{if(!pendingCompletion)return;try{await finishReply(pendingCompletion);await refreshHistory();showToast('Jawaban sudah tersimpan.');}catch(error){showToast(error.message);}};
  el('tutorBackupReply').onclick=()=>{if(!pendingCompletion)return;const url=URL.createObjectURL(new Blob([pendingCompletion.reply],{type:'text/plain;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='julco-jawaban-belum-tersimpan.txt';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
  el('tutorDiscardReply').onclick=async()=>{if(!pendingCompletion)return;try{await request('/turns/'+pendingCompletion.turn_id,'DELETE');}catch(error){if(!/sudah|tidak ditemukan/.test(error.message)){showToast(error.message);return;}}rememberUnstored(null);await refreshHistory();showToast('Jawaban tertunda dilepas. Lo bisa mulai bertanya lagi.');};
  el('tutorOrphan').onclick=async()=>{
    el('tutorOrphan').disabled=true;
    try{await bridge('cancel',{conversation_id:currentId||undefined}).promise.catch(()=>{});for(const turn of orphaned)await request('/turns/'+turn.turn_id,'DELETE');await checkPending();addAssistantMessage('system','Pengiriman tertunda sudah dibatalkan di JUL.CO. Cek tab DeepSeek jika pesan sempat terkirim; tidak ada pengiriman ulang otomatis.');}
    catch(error){showToast(error.message);}finally{el('tutorOrphan').disabled=false;}
  };
  function busy(value){setAssistantLoading(value);for(const id of ['tutorNew','tutorConversation','tutorIncludeMaterial','tutorMemoryButton','tutorOrphan','tutorRecover'])el(id).disabled=value;el('tutorCancel').hidden=!value;}
  el('tutorLook').onclick=async()=>{if(!activeSend?.requestId)return;try{await bridge('open',{conversation_id:currentId}).promise;}catch(error){showToast(error.message);}};
  el('tutorCancel').onclick=async()=>{
    const send=activeSend;if(!send)return;send.cancelled=true;
    try{await bridge('cancel',{conversation_id:currentId,request_id:send.requestId}).promise;}catch{}
    const pending=pendingBridge.get(send.requestId);if(pending){clearTimeout(pending.timer);pendingBridge.delete(send.requestId);pending.reject(new Error('Menunggu dibatalkan. Periksa tab DeepSeek sebelum mengirim ulang.'));}
  };
  async function send(message){
    const text=String(message||'').trim();if(!text&&!state.assistantFile)return;if(state.assistantBusy)return;
    openAssistant();
    if(pendingCompletion){showToast('Simpan jawaban sebelumnya dulu lewat tombol di atas.');return;}
    if(state.assistantFile){addAssistantMessage('system','Lampiran langsung belum didukung penghubung web. Tambahkan PDF di Materi Saya agar teks halaman aktif bisa ikut dikirim; gambar perlu dibuka langsung di DeepSeek. Pesan belum dikirim.');return;}
    if(loading)await loading;
    if(state.assistantBusy)return;
    busy(true);let prepared, answerReceived=false, hasExtension=false, lookTimer;
    activeSend={cancelled:false};
    connection('Menyiapkan pesan…');
    el('assistantLoading').querySelector('.assistant-loading-spinner + span').textContent='Menyiapkan pesan';
    try{
      const status=await bridge('status',{conversation_id:currentId||undefined}).promise;
      if(!status?.installed)throw new Error('Ekstensi JUL.CO belum tersambung. Buka Sambungan untuk panduan.');
      hasExtension=true;
      if(legacy){const c=await request('/conversations','POST',{});currentId=c.id;legacy=false;drawHistory([]);}
      let context={topic:'',context:''};
      const greeting=/^(?:halo|hai|hi|hello|hey)(?:[\s,]+(?:deepseek|tutor|bro))?[\s.!?]*$/i.test(text);
      if(!greeting&&el('tutorIncludeMaterial').checked){context=await window.JulFreeStudy?.context()||context;if(!context.topic&&['learn','practice'].includes(state.currentView)&&state.currentTopic)context={topic:state.currentTopic.title,context:'Topik aktif: '+state.currentTopic.title+'. Isi sumber belum disertakan.'};}
      if(activeSend.cancelled)throw new Error('Pengiriman dibatalkan.');
      prepared=await request('/prepare','POST',{message:text,...context,conversation_id:currentId||null});currentId=prepared.conversation_id;
      if(activeSend.cancelled)throw new Error('Pengiriman dibatalkan.');
      el('tutorLastContext').hidden=false;el('tutorContextList').textContent=prepared.memory_used?.length?prepared.memory_used.map(e=>kinds[e.kind]+': '+e.content+(e.source?'\nRujukan: '+e.source:'')).join('\n\n'):'Tidak ada memori jangka panjang yang disertakan.';
      addAssistantMessage('user',text);connection('DeepSeek web · mengirim pertanyaan…');
      setAssistantLoading(true);
      const list=el('assistantMessages'), waiting=el('assistantLoading');
      list.append(waiting);list.scrollTop=list.scrollHeight;
      waiting.querySelector('.assistant-loading-spinner + span').textContent='Menunggu teks dari DeepSeek';
      if(el('assistantInput').value.trim()===text)el('assistantInput').value='';
      const run=bridge('send',{prompt:prepared.prompt,conversation_id:currentId},turnProgress);activeSend.requestId=run.id;
      lookTimer=setTimeout(()=>{if(activeSend?.requestId===run.id&&!activeSend.cancelled)el('tutorLook').hidden=false;},12000);
      const answer=await run.promise;answerReceived=true;
      clearTimeout(lookTimer);el('tutorLook').hidden=true;el('tutorCancel').hidden=true;
      const payload={turn_id:prepared.turn_id,reply:answer.reply,remote_url:answer.remote_url||''};rememberUnstored(payload);
      await finishReply(payload);
      connection('DeepSeek web · siap',true);
    }catch(error){
      if(prepared&&!answerReceived)await request('/turns/'+prepared.turn_id,'DELETE').catch(()=>{});
      addAssistantMessage('system',error.message);connection(answerReceived?'Jawaban diterima · belum tersimpan':error.message);
      if(!hasExtension&&!activeSend.cancelled&&!setup.open)setup.showModal();
    }finally{clearTimeout(lookTimer);el('tutorLook').hidden=true;activeSend=null;busy(false);if(answerReceived&&!pendingCompletion)await refreshHistory();}
  }
  window.JulTutor={send,refreshHistory,exportLatest(){if(legacy)return false;if(!latest){showToast('Belum ada jawaban untuk diunduh.');return true;}location.href='/api/tutor-memory/messages/'+latest.id+'/export?format='+encodeURIComponent(el('assistantExportFormat').value);return true;}};
  el('assistantInput').maxLength=16000;
  el('assistantInput').placeholder='Tanya apa yang mau lo pelajari…';
  refreshHistory();checkConnection();
})();
