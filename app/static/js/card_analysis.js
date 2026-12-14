(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  let analysis = null, knowledge = null, page = 1, searchSerial = 0;
  const calls = {mutant:'匹配策展突变',wildtype:'与参考残基一致',other:'其他残基',no_align:'未覆盖',frameshift_manual:'移码需人工核对'};
  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (cls) node.className = cls;
    return node;
  }
  function status(id, message, error = false) {
    $(id).textContent = message; $(id).className = 'card-status' + (error ? ' error' : '');
  }
  async function api(path, options) {
    const response = await fetch(path, options);
    const data = await response.json();
    if (!response.ok || !data.success) throw new Error(data.message || '请求失败，请稍后重试');
    return data;
  }
  function table(headers, rows) {
    if (!rows.length) return el('div', '没有匹配记录。', 'card-empty');
    const wrap = el('div', null, 'card-table-wrap'), grid = el('table', null, 'card-table');
    const head = el('tr'); headers.forEach(x => head.append(el('th', x)));
    const thead = el('thead'); thead.append(head); grid.append(thead);
    const body = el('tbody');
    rows.forEach(row => {
      const tr = el('tr');
      row.forEach(value => { const td = el('td'); td.append(value instanceof Node ? value : document.createTextNode(value == null || value === '' ? '—' : String(value))); tr.append(td); });
      body.append(tr);
    });
    grid.append(body); wrap.append(grid); return wrap;
  }
  function geneLink(aro) {
    const button = el('button', aro, 'card-link'); button.type = 'button';
    button.addEventListener('click', () => detail(aro)); return button;
  }
  function download(name, content, type) {
    const url = URL.createObjectURL(new Blob([content], {type}));
    const a = el('a'); a.href = url; a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function detail(aro) {
    $('card-detail-title').textContent = aro;
    $('card-detail-body').replaceChildren(el('p', '正在加载…'));
    $('card-detail').showModal();
    try {
      const {gene:g} = await api('/api/card/gene/' + encodeURIComponent(aro));
      $('card-detail-title').textContent = g.gene_name + ' · ' + g.aro_accession;
      const body = $('card-detail-body'); body.replaceChildren();
      body.append(table(['模型','药物类别','耐药机制','来源菌种'], [[g.model_type,g.drug,g.mech,g.organism]]));
      body.append(el('h3','已知位点'),table(['突变','类型','文献编号'],g.mutations.map(m => [m.mutation,m.parameter_type,m.citation])));
      body.append(el('h3','参考序列'));
      g.sequences.forEach(s => {
        const item = el('details'); item.append(el('summary',s.seq_type + ' · ' + (s.protein_accession || s.dna_accession || '') + ' · ' + s.sequence.length + ' 字符'),el('pre',s.sequence)); body.append(item);
      });
      body.append(el('h3','文献'),table(['PMID','DOI','ISBN'],g.literature.map(r => [r.pmid,r.doi,r.isbn])));
    } catch (error) { $('card-detail-body').replaceChildren(el('p',error.message,'card-status error')); }
  }
  $('card-detail-close').onclick = () => $('card-detail').close();
  function renderAnalysis(data) {
    const root = $('card-analysis-results'); root.replaceChildren();
    data.warnings.forEach(message => root.append(el('div',message,'card-note card-warning')));
    root.append(el('h2','相似参考基因','card-result-heading'));
    root.append(table(['ARO','参考基因','相似度','查询覆盖度','参考覆盖度','模型','来源菌种','药物类别','机制'],
      data.hits.map(h => [geneLink(h.aro_accession),h.gene_name,h.ident+'%',h.query_cov+'%',h.reference_cov+'%',h.model_type,h.organism,h.drug,h.mech])));
    root.append(el('h2','已知位点核对','card-result-heading'));
    if (!data.variants.length) root.append(el('div','未找到满足相似度和覆盖度条件的位点参考模型。','card-empty'));
    data.variants.forEach(v => {
      const card = el('section',null,'card-variant');
      card.append(el('h3',v.gene_name),geneLink(v.aro_accession),
        el('p',v.space+' · 相似度 '+v.ident+'% · 参考覆盖度 '+v.reference_cov+'% · 方向/读框 '+v.frame,'card-muted'));
      if (v.warning) card.append(el('div',v.warning,'card-note card-warning'));
      card.append(el('p',v.carried.length ? '完整匹配的策展记录：'+v.carried.join('；') : '没有完整匹配的策展突变记录。'));
      const details = el('details'); details.append(el('summary','查看逐位点结果（'+v.variants.length+'）'));
      details.append(table(['策展记录','位置','参考','目标突变','查询残基','核对结果'],
        v.variants.map(x => [x.record,x.pos,x.ref,x.mut,x.qres,calls[x.call] || x.call])));
      card.append(details);
      const differences = el('details'); differences.append(el('summary','对齐区内残基替换差异（'+v.differences.length+'）'),el('pre',JSON.stringify(v.differences,null,2))); card.append(differences);
      root.append(card);
    });
  }
  $('card-analyze').onclick = async () => {
    const button = $('card-analyze'); button.disabled = true; $('card-export').disabled = true; analysis = null;
    $('card-analysis-results').replaceChildren(); status('card-analysis-status','正在比对参考序列并核对位点，请稍候…');
    try {
      const data = await api('/api/card/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sequence:$('card-sequence').value})});
      analysis = data; renderAnalysis(data); $('card-export').disabled = false;
      status('card-analysis-status','分析完成 · '+data.type+' · '+data.length+' 字符 · CARD '+data.version);
    } catch (error) { status('card-analysis-status',error.message,true); }
    finally { button.disabled = false; }
  };
  $('card-file').onchange = async event => {
    const file = event.target.files[0]; if (!file) return;
    try {
      if (file.size > 32768) throw new Error('文件超过 32 KB，请上传单条目标基因序列。');
      $('card-sequence').value = await file.text(); status('card-analysis-status','已载入 '+file.name+'，点击开始分析。');
    } catch (error) { status('card-analysis-status',error.message,true); }
  };
  $('card-example').onclick = async () => {
    $('card-example').disabled = true;
    try {
      const data = await api('/api/card/gene/ARO:3000589');
      const seq = data.gene.sequences.find(x => x.seq_type === 'protein');
      if (!seq) throw new Error('参考库中没有 NDM-1 蛋白序列');
      $('card-sequence').value = '>NDM-1 | ARO:3000589\n'+seq.sequence;
      status('card-analysis-status','已载入数据库中的 NDM-1 参考序列，可用于验证查询流程。');
    } catch (error) { status('card-analysis-status',error.message,true); }
    finally { $('card-example').disabled = false; }
  };
  $('card-export').onclick = () => { if (analysis) download('CARD-analysis.json',JSON.stringify(analysis,null,2),'application/json;charset=utf-8'); };
  function mutationFields() {
    document.querySelectorAll('.card-mutation-filter').forEach(item => { item.hidden = $('card-mode').value !== 'mutations'; });
  }
  $('card-mode').onchange = mutationFields;
  async function search(newPage) {
    page = newPage;
    const serial = ++searchSerial;
    const params = new URLSearchParams(new FormData($('card-search-form'))); params.set('page',page);
    status('card-search-status','正在查询…'); knowledge = null; $('card-csv').disabled = true;
    $('card-prev').disabled = true; $('card-next').disabled = true;
    try {
      const data = await api('/api/card/knowledge?'+params);
      if (serial !== searchSerial) return;
      knowledge = data;
      const isMutation = params.get('mode') === 'mutations';
      const headers = ['ARO','基因名称','来源菌种','药物类别','机制',isMutation?'突变':'位点记录数',isMutation?'类型':'模型'];
      $('card-knowledge-results').replaceChildren(table(headers,data.items.map(g =>
        [geneLink(g.aro_accession),g.gene_name,g.organism,g.drug,g.mech,isMutation?g.mutation:g.mutation_count,isMutation?g.parameter_type:g.model_type])));
      status('card-search-status','共 '+data.total.toLocaleString()+' 条记录 · CARD '+data.version);
      $('card-page-number').textContent = data.page+' / '+Math.max(1,Math.ceil(data.total/data.per_page));
      $('card-prev').disabled = data.page <= 1; $('card-next').disabled = data.page*data.per_page >= data.total;
      $('card-csv').disabled = !data.items.length;
    } catch (error) {
      if (serial !== searchSerial) return;
      status('card-search-status',error.message,true); $('card-knowledge-results').replaceChildren(); $('card-page-number').textContent = '';
    }
  }
  $('card-search-form').onsubmit = event => { event.preventDefault(); search(1); };
  $('card-search-form').onreset = () => setTimeout(() => { mutationFields(); search(1); },0);
  $('card-prev').onclick = () => search(page-1); $('card-next').onclick = () => search(page+1);
  $('card-csv').onclick = () => {
    if (!knowledge) return;
    const columns = ['aro_accession','gene_name','model_type','organism','drug','mech','mutation','parameter_type','citation'];
    const quote = value => { let text = String(value == null ? '' : value); if (/^[=+@-]/.test(text)) text = "'"+text; return '"'+text.replace(/"/g,'""')+'"'; };
    const rows = [columns, ...knowledge.items.map(row => columns.map(key => row[key]))];
    download('CARD-knowledge-page-'+knowledge.page+'.csv','\ufeff'+rows.map(row=>row.map(quote).join(',')).join('\r\n'),'text/csv;charset=utf-8');
  };
  for (const name of ['analysis','knowledge']) {
    $('tab-'+name).onclick = () => {
      for (const tab of ['analysis','knowledge']) {
        const active = name === tab; $('tab-'+tab).classList.toggle('active',active);
        $('tab-'+tab).setAttribute('aria-selected',String(active)); $('panel-'+tab).hidden = !active;
      }
      if (name === 'knowledge' && !knowledge) search(1);
    };
  }
  api('/api/card/stats').then(data => {
    $('card-version').textContent = data.source ? 'CARD '+data.source.version : '尚未导入参考库';
    for (const [key,label] of [['gene','参考基因 / 模型'],['sequence','DNA / 蛋白参考序列'],['mutation','策展突变记录'],['taxon','来源菌种 / 分类单元']]) {
      const node = el('div',null,'card-stat'); node.append(el('strong',(data.counts[key]||0).toLocaleString()),el('span',label)); $('card-stats').append(node);
    }
  }).catch(error => { $('card-version').textContent = '数据库未就绪'; status('card-analysis-status',error.message,true); });
})();
