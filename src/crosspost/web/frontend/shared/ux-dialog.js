/* Shared keyboard/focus controller for modal dialogs; no API effects. */
(() => {
  "use strict";
  const stack=[];
  const selector='a[href],button,input,select,textarea,summary,[tabindex],[contenteditable="true"]';
  function mount(panel,onClose) {
    if(!panel) throw Error("Missing dialog");
    const previous=document.activeElement;
    const token={panel};
    stack.push(token);
    const top=()=>stack[stack.length-1]===token;
    function candidates(){
      return [...panel.querySelectorAll(selector)].filter(el=>
        el.tabIndex>=0&&!el.matches(":disabled")&&!el.closest("[hidden],[inert]")&&
        el.getClientRects().length&&getComputedStyle(el).visibility!=="hidden");
    }
    function first(){(candidates()[0]||panel).focus({preventScroll:true});}
    function focusIn(event){if(top()&&!panel.contains(event.target))first();}
    function keyDown(event){
      if(!top()||event.defaultPrevented)return;
      if(event.key==="Escape"){
        event.preventDefault();event.stopPropagation();onClose();return;
      }
      if(event.key!=="Tab")return;
      const all=candidates(), active=document.activeElement;
      if(!all.length){event.preventDefault();panel.focus();return;}
      if(!all.includes(active)||(event.shiftKey&&active===all[0])||(!event.shiftKey&&active===all[all.length-1])){
        event.preventDefault();(event.shiftKey?all[all.length-1]:all[0]).focus();
      }
    }
    document.addEventListener("keydown",keyDown);
    document.addEventListener("focusin",focusIn);
    if(!panel.contains(previous))first();
    return ()=>{
      const wasTop=top(), index=stack.indexOf(token);
      if(index<0)return;
      stack.splice(index,1);
      document.removeEventListener("keydown",keyDown);
      document.removeEventListener("focusin",focusIn);
      if(wasTop){
        const current=stack[stack.length-1]?.panel;
        if(previous?.isConnected&&(!current||current.contains(previous)))previous.focus({preventScroll:true});
        else if(current?.isConnected)current.focus({preventScroll:true});
      }
    };
  }
  window.CrosspostDialog=Object.freeze({mount});
})();
