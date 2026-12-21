"use client";
import {useEffect,useRef,type ReactNode} from "react";
export default function Modal({title,onClose,children}:{title:string;onClose:()=>void;children:ReactNode}){
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{const node=dialog.current;if(node&&!node.open)node.showModal();return()=>{node?.close();};},[]);
  return <dialog ref={dialog} className="workflow-modal" aria-label={title} onCancel={event=>{event.preventDefault();onClose();}}><div className="panel-heading"><h2>{title}</h2><button type="button" className="icon-button" aria-label="Close dialog" onClick={onClose}>×</button></div>{children}</dialog>;
}
