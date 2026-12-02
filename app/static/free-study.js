(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const view = byId("view-free-study");
  if (!view) return;
  const escape = value => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
  let shelf = {materials:[],selected_id:null,font:null};
  let active = null, ready = false, loading = null, noteTimer, saveQueue = Promise.resolve();
  let pdfModule, pdfTask, pdfDoc, pdfId, drawing, renderVersion = 0, zoom = 1, loadedFont;
  const kinds = {pdf:"PDF",image:"Gambar",text:"Teks",link:"Tautan"};
  const draftKey = id => "julco.free.notes." + id;
  const questionKey = id => "julco.free.question." + id;
  const localRead = key => {try{return localStorage.getItem(key);}catch{return null;}};
  const localWrite = (key,value) => {try{localStorage.setItem(key,value);}catch{}};
  const localRemove = key => {try{localStorage.removeItem(key);}catch{}};
  function notice(message="",error=false) {
    byId("freeStatus").textContent=message;
    byId("freeStatus").classList.toggle("error",error);
  }
  async function request(path="",options={}) {
    const response=await fetch("/api/free-study"+path,options);
    const payload=await response.json().catch(()=>({}));
    if(!response.ok) {
      const detail=payload.detail;
      throw new Error(typeof detail==="string"?detail:"Belum berhasil disimpan. Coba lagi.");
    }
    return payload;
  }
  const json = (method,body) => ({method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  async function load() {
    if(ready)return;
    if(loading)return loading;
    loading=(async()=>{
      try {
        shelf=await request(); ready=true;
        renderShelf(); await applyFont(shelf.font);
        const chosen=shelf.materials.find(m=>m.id===shelf.selected_id)||shelf.materials[0];
        if(chosen)await select(chosen.id);
      }catch(error){notice(error.message,true);}
      finally{loading=null;}
    })();
    return loading;
  }
  function renderShelf() {
    byId("freeShelf").innerHTML=shelf.materials.map(m=>'<button type="button" class="free-material" data-material="'+escape(m.id)+'" aria-pressed="'+String(m.id===active?.id)+'"><strong>'+escape(m.title)+'</strong><small>'+kinds[m.kind]+(m.kind==="pdf"?" · "+m.pages+" halaman":"")+'</small></button>').join("");
    byId("freeEmpty").hidden=!!shelf.materials.length;
    byId("freeWorkspace").hidden=!active;
  }
  function saveMaterial(id,patch) {
    const material=shelf.materials.find(m=>m.id===id);
    if(material)Object.assign(material,patch);
    byId("freeSaved").textContent="Menyimpan…";
    const job=saveQueue.then(()=>request("/materials/"+encodeURIComponent(id),json("PATCH",patch)));
    saveQueue=job.catch(()=>{});
    job.then(()=>{
      if("notes" in patch&&localRead(draftKey(id))===patch.notes)localRemove(draftKey(id));
      if(active?.id===id)byId("freeSaved").textContent="Tersimpan";
    }).catch(error=>{byId("freeSaved").textContent="Belum tersimpan";notice(error.message,true);});
    return job;
  }
  function flushNotes() {
    if(!noteTimer||!active)return;
    clearTimeout(noteTimer);noteTimer=null;
    saveMaterial(active.id,{notes:byId("freeNotes").value}).catch(()=>{});
  }
  async function select(id) {
    flushNotes();
    active=shelf.materials.find(m=>m.id===id); if(!active)return;
    zoom=1; shelf.selected_id=id;renderShelf();
    byId("freeTitle").value=active.title;
    const draft=localRead(draftKey(id));
    byId("freeNotes").value=draft??active.notes??"";
    byId("freeQuestion").value=localRead(questionKey(id))??"";
    byId("freeSaved").textContent="Tersimpan";
    if(draft!==null&&draft!==active.notes)saveMaterial(id,{notes:draft}).catch(()=>{});
    const original=byId("freeOriginal");original.hidden=!active.url;original.href=active.url||"#";
    request("/preferences",json("PATCH",{selected_id:id})).catch(e=>notice(e.message,true));
    await renderReader();
  }
  async function renderReader() {
    if(!active)return;
    const version=++renderVersion, material=active, reader=byId("freeReader");
    if(drawing){drawing.cancel();drawing=null;}
    byId("freePdfControls").hidden=material.kind!=="pdf";
    if(material.kind==="text") {reader.innerHTML="<pre></pre>";reader.querySelector("pre").textContent=material.text||"";return;}
    if(material.kind==="image") {reader.innerHTML='<img alt="'+escape(material.title)+'" src="'+escape(material.url)+'">';return;}
    if(material.kind==="link") {reader.innerHTML='<div class="free-link"><h2>'+escape(material.title)+'</h2><p>Sumber ini dibuka di situs aslinya. Catatan lo tetap bisa ditulis di sini.</p><a class="ghost-button" href="'+escape(material.url)+'" target="_blank" rel="noopener noreferrer">Buka sumber ↗</a></div>';return;}
    updatePageControls();
    reader.textContent="Membuka PDF…";
    try {
      if(!pdfModule){pdfModule=await import("/static/vendor/pdfjs/pdf.min.mjs");pdfModule.GlobalWorkerOptions.workerSrc="/static/vendor/pdfjs/pdf.worker.min.mjs";}
      if(version!==renderVersion)return;
      if(pdfId!==material.id) {
        if(pdfTask)await pdfTask.destroy();
        if(version!==renderVersion)return;
        pdfId=material.id;pdfDoc=null;pdfTask=pdfModule.getDocument(material.url);
        pdfDoc=await pdfTask.promise;
      }else if(!pdfDoc)pdfDoc=await pdfTask.promise;
      if(version!==renderVersion)return;
      const page=await pdfDoc.getPage(material.page||1);
      if(version!==renderVersion)return;
      const natural=page.getViewport({scale:1});
      const scale=Math.max(220,reader.clientWidth-32)/natural.width*zoom;
      const viewport=page.getViewport({scale}), ratio=Math.min(devicePixelRatio||1,2);
      reader.innerHTML="<canvas></canvas>";
      const canvas=reader.querySelector("canvas");
      canvas.width=Math.floor(viewport.width*ratio);canvas.height=Math.floor(viewport.height*ratio);
      canvas.style.width=viewport.width+"px";canvas.style.height=viewport.height+"px";
      canvas.setAttribute("role","img");canvas.setAttribute("aria-label",material.title+", halaman "+material.page+" dari "+material.pages);
      drawing=page.render({canvasContext:canvas.getContext("2d"),viewport,transform:ratio===1?null:[ratio,0,0,ratio,0,0]});
      await drawing.promise;
      if(version===renderVersion)drawing=null;
    }catch(error){
      if(version!==renderVersion||error.name==="RenderingCancelledException")return;
      reader.innerHTML='<p>PDF belum bisa ditampilkan. <a href="'+escape(material.url)+'" target="_blank" rel="noopener noreferrer">Buka file asli ↗</a></p>';
    }
  }
  function updatePageControls() {
    byId("freePage").value=active.page||1;byId("freePage").max=active.pages;
    byId("freePageCount").textContent="/ "+active.pages;
    byId("freePrev").disabled=active.page<=1;byId("freeNext").disabled=active.page>=active.pages;
    byId("freeOriginal").href=active.url+"#page="+active.page;
  }
  function turnPage(value) {
    if(active?.kind!=="pdf")return;
    const page=Math.max(1,Math.min(active.pages,Math.floor(Number(value)||1)));
    saveMaterial(active.id,{page}).catch(()=>{});renderReader();
  }
  function tab(name) {
    byId("freeNotesPane").hidden=name!=="notes";
    byId("freeDeepseekPane").hidden=name!=="deepseek";
    byId("freeNotesTab").setAttribute("aria-selected",String(name==="notes"));
    byId("freeDeepseekTab").setAttribute("aria-selected",String(name==="deepseek"));
  }
  const addDialog=document.createElement("dialog");
  addDialog.className="free-dialog";
  addDialog.setAttribute("aria-labelledby","freeAddTitle");
  addDialog.innerHTML='<form id="freeAddForm"><header><h2 id="freeAddTitle">Tambah materi</h2><button type="button" data-close aria-label="Tutup tambah materi">×</button></header><div class="free-tabs" aria-label="Jenis materi"><button type="button" data-add-kind="file" aria-selected="true">File</button><button type="button" data-add-kind="text" aria-selected="false">Teks</button><button type="button" data-add-kind="link" aria-selected="false">Tautan</button></div><label for="freeNewTitle">Judul <small>(boleh dikosongkan untuk file)</small></label><input id="freeNewTitle" maxlength="180" placeholder="Misalnya: materi pertemuan hari ini"><div data-add-panel="file"><label for="freeFile">Pilih file</label><input id="freeFile" type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,.md"><p class="free-hint">PDF, gambar, TXT, atau Markdown · maks. 25 MB. Untuk PowerPoint, simpan sebagai PDF dulu.</p></div><div data-add-panel="text" hidden><label for="freeText">Isi materi</label><textarea id="freeText" placeholder="Tempel materi atau tulis topik yang mau dipelajari…"></textarea></div><div data-add-panel="link" hidden><label for="freeLink">Tautan sumber</label><input id="freeLink" type="url" placeholder="https://…"></div><p class="free-error" id="freeAddError" role="alert"></p><footer><button type="button" class="ghost-button" data-close>Batal</button><button type="submit" class="primary-button" id="freeAddSubmit">Tambahkan</button></footer></form>';
  document.body.append(addDialog);
  addDialog.querySelectorAll('[data-add-panel][hidden] input, [data-add-panel][hidden] textarea').forEach(field=>field.disabled=true);
  let addKind="file";
  function showAdd() {byId("freeAddError").textContent="";addDialog.showModal();}
  addDialog.addEventListener("click",event=>{
    if(event.target.closest("[data-close]"))addDialog.close();
    const button=event.target.closest("[data-add-kind]");
    if(button) {
      addKind=button.dataset.addKind;
      addDialog.querySelectorAll("[data-add-kind]").forEach(b=>b.setAttribute("aria-selected",String(b.dataset.addKind===addKind)));
      addDialog.querySelectorAll("[data-add-panel]").forEach(p=>{
        p.hidden=p.dataset.addPanel!==addKind;
        p.querySelectorAll("input, textarea").forEach(field=>field.disabled=p.hidden);
      });
    }
  });
  byId("freeAddForm").onsubmit=async event=>{
    event.preventDefault();const submit=byId("freeAddSubmit");submit.disabled=true;
    byId("freeAddError").textContent="";
    try {
      const title=byId("freeNewTitle").value.trim();let material;
      if(addKind==="file"){
        const file=byId("freeFile").files[0];if(!file)throw new Error("Pilih file dulu.");
        if(file.size>25*1024*1024)throw new Error("Ukuran file maksimal 25 MB.");
        material=await request("/upload",{method:"POST",headers:{"Content-Type":"application/octet-stream","X-Filename":encodeURIComponent(file.name),"X-Title":encodeURIComponent(title)},body:file});
      }else {
        if(!title)throw new Error("Isi judulnya dulu.");
        material=await request("/materials",json("POST",{title,kind:addKind,...(addKind==="text"?{text:byId("freeText").value}:{url:byId("freeLink").value})}));
      }
      shelf.materials.push(material);addDialog.close();byId("freeAddForm").reset();
      await select(material.id);notice("Materi ditambahkan.");
    }catch(error){byId("freeAddError").textContent=error.message;}
    finally{submit.disabled=false;}
  };
  const fontDialog=document.createElement("dialog");
  fontDialog.className="free-dialog";fontDialog.setAttribute("aria-labelledby","freeFontTitle");
  fontDialog.innerHTML='<header><h2 id="freeFontTitle">Font ruang belajar</h2><button type="button" data-close aria-label="Tutup pengaturan font">×</button></header><p>Pakai font yang nyaman buat lo. Pengaturan ini hanya untuk Materi Saya.</p><p id="freeCurrentFont" class="free-hint">Font JUL.CO</p><label for="freeFontFile">Tambahkan font sendiri</label><input type="file" id="freeFontFile" accept=".woff,.woff2,.ttf,.otf"><p class="free-hint">WOFF, WOFF2, TTF, atau OTF · maks. 5 MB. Font tidak mengubah tulisan di dalam PDF.</p><p id="freeFontError" class="free-error" role="alert"></p><footer><button type="button" id="freeFontReset" class="ghost-button">Pakai font JUL.CO</button><button type="button" id="freeFontSave" class="primary-button">Pakai font</button></footer>';
  document.body.append(fontDialog);
  fontDialog.addEventListener("click",event=>{if(event.target.closest("[data-close]"))fontDialog.close();});
  async function applyFont(font) {
    if(!font){view.style.removeProperty("--free-font");if(loadedFont)document.fonts.delete(loadedFont);loadedFont=null;return;}
    try {
      const face=new FontFace("JulcoPersonal", 'url("'+font.url+'")');
      await face.load();if(loadedFont)document.fonts.delete(loadedFont);
      loadedFont=face;document.fonts.add(face);view.style.setProperty("--free-font",'"JulcoPersonal", var(--sans)');
    }catch{notice("Font belum bisa dibaca. Font JUL.CO tetap digunakan.",true);}
  }
  byId("freeFontButton").onclick=()=>{byId("freeCurrentFont").textContent=shelf.font?.name||"Font JUL.CO";byId("freeFontError").textContent="";fontDialog.showModal();};
  byId("freeFontSave").onclick=async()=>{
    const button=byId("freeFontSave");button.disabled=true;
    try{
      const file=byId("freeFontFile").files[0];if(!file)throw new Error("Pilih file font dulu.");
      if(file.size>5*1024*1024)throw new Error("Ukuran font maksimal 5 MB.");
      try { await new FontFace("JulcoFontCheck",await file.arrayBuffer()).load(); }
      catch { throw new Error("Font ini tidak bisa dibaca browser. Pilih file font lain."); }
      shelf.font=await request("/font",{method:"POST",headers:{"Content-Type":"application/octet-stream","X-Filename":encodeURIComponent(file.name)},body:file});
      await applyFont(shelf.font);fontDialog.close();
    }catch(e){byId("freeFontError").textContent=e.message;}finally{button.disabled=false;}
  };
  byId("freeFontReset").onclick=async()=>{
    try{await request("/preferences",json("PATCH",{font_id:null}));shelf.font=null;await applyFont(null);fontDialog.close();}
    catch(e){byId("freeFontError").textContent=e.message;}
  };
  byId("freeAdd").onclick=showAdd;
  document.addEventListener("click",event=>{
    if(event.target.closest('[data-view="free-study"]'))load();
    if(event.target.closest("[data-free-add]"))showAdd();
    const material=event.target.closest("[data-material]");
    if(material)select(material.dataset.material);
  });
  byId("freeTitle").onchange=()=>{
    const title=byId("freeTitle").value.trim();
    if(!title){byId("freeTitle").value=active.title;return;}
    saveMaterial(active.id,{title}).then(renderShelf).catch(()=>{});
  };
  byId("freeNotes").oninput=()=>{
    if(!active)return;
    const id=active.id,value=byId("freeNotes").value;localWrite(draftKey(id),value);
    byId("freeSaved").textContent="Menyimpan…";clearTimeout(noteTimer);
    noteTimer=setTimeout(()=>{noteTimer=null;saveMaterial(id,{notes:value}).catch(()=>{});},600);
  };
  byId("freeQuestion").oninput=()=>{if(active)localWrite(questionKey(active.id),byId("freeQuestion").value);};
  byId("freeCopy").onclick=async()=>{
    if(!active)return;
    const question=byId("freeQuestion").value.trim();
    if(!question){notice("Tulis dulu bagian yang mau lo bahas.",true);byId("freeQuestion").focus();return;}
    const context=["Aku sedang belajar: "+active.title,active.kind==="pdf"?"Halaman PDF: "+active.page:"",active.kind==="link"?"Sumber: "+active.url:"",active.kind==="text"?"Materi:\n"+active.text:"", "Pertanyaanku:\n"+question,byId("freeNotes").value.trim()?"Catatanku:\n"+byId("freeNotes").value.trim():"","Bantu aku memahami satu langkah dulu. Pisahkan penjelasan sumber dan contoh tambahan. Kalau sumber belum dilampirkan atau tidak cukup, bilang terus terang; jangan mengarang isi/halaman."].filter(Boolean).join("\n\n");
    try{await navigator.clipboard.writeText(context);notice("Tersalin. Tempel di DeepSeek, lalu lampirkan file kalau diperlukan.");}
    catch{notice("Clipboard belum diizinkan browser. Pertanyaan dan catatan bisa disalin manual.",true);}
  };
  byId("freeNotesTab").onclick=()=>tab("notes");byId("freeDeepseekTab").onclick=()=>tab("deepseek");
  byId("freeTutor").onclick=()=>{openAssistant();if(byId("freeQuestion").value.trim())byId("assistantInput").value=byId("freeQuestion").value;byId("assistantInput").focus();};
  byId("freePrev").onclick=()=>turnPage(active.page-1);byId("freeNext").onclick=()=>turnPage(active.page+1);
  byId("freePage").onchange=()=>turnPage(byId("freePage").value);
  byId("freePage").onkeydown=event=>{if(event.key==="Enter")turnPage(byId("freePage").value);};
  byId("freeZoomIn").onclick=()=>{zoom=Math.min(2.5,zoom+.25);renderReader();};
  byId("freeZoomOut").onclick=()=>{zoom=Math.max(.5,zoom-.25);renderReader();};
  let resizeTimer;window.addEventListener("resize",()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{if(active?.kind==="pdf"&&view.classList.contains("active"))renderReader();},200);});
  window.JulFreeStudy = {
    async context() {
      if(!active || !view.classList.contains("active")) return null;
      const material={...active}, pageNumber=material.page, notes=byId("freeNotes").value;
      let text=material.kind==="text"?material.text:"";
      if(material.kind==="pdf" && pdfDoc && pdfId===material.id) {
        const page=await pdfDoc.getPage(pageNumber);
        const content=await page.getTextContent();
        text=content.items.map(item=>item.str+(item.hasEOL?"\n":" ")).join("");
      }
      const context=["Materi: "+material.title,material.kind==="pdf"?"Halaman PDF: "+pageNumber:"",
        material.kind==="link"?"Tautan (isinya belum dibaca): "+material.url:"",
        text?"Teks materi/halaman aktif:\n"+text.slice(0,16000):"Isi gambar/halaman belum terbaca. Jangan mengaku sudah melihatnya.",
        "Catatan pengguna:\n"+notes.slice(0,5000)].filter(Boolean).join("\n\n");
      return {topic:material.title,context:context.slice(0,24000)};
    }
  };
  if(location.hash==="#free-study"){setView("free-study");load();}
})();

