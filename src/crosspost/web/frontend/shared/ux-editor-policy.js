/* Presentation only: server remains authoritative. */
(() => {
  "use strict";
  function usePolicy({useState,useEffect}) {
    const [value,setValue]=useState(null),[attempt,setAttempt]=useState(0);
    useEffect(()=>{
      const controller=new AbortController();
      fetch("/editor/config",{credentials:"same-origin",cache:"no-store",signal:controller.signal})
        .then(r=>{if(!r.ok)throw Error("Config unavailable");return r.json();})
        .then(data=>{
          if(typeof data?.live_publication!=="boolean"||typeof data?.external_sources!=="boolean")
            throw Error("Invalid config");
          if(!controller.signal.aborted)setValue({attempt,kind:"ready",live:data.live_publication,externalSources:data.external_sources,bulkImport:data.bulk_import===true,operatorConnections:data.operator_connections===true});
        }).catch(()=>{if(!controller.signal.aborted)setValue({attempt,kind:"error",live:false,externalSources:false,bulkImport:false,operatorConnections:false});});
      return ()=>controller.abort();
    },[attempt]);
    return {...(value?.attempt===attempt?value:{kind:"loading",live:false,externalSources:false,bulkImport:false,operatorConnections:false}),reload:()=>setAttempt(x=>x+1)};
  }
  window.CrosspostEditorPolicy=Object.freeze({usePolicy});
})();
