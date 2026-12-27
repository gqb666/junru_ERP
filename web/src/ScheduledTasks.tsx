import {useState} from 'react'
import {Plus} from 'lucide-react'
import {rememberFolder,useFolders} from './Folders'
import {WorkspaceTitle,useWorkspace} from './Workspace'
import {Btn} from './ui'
import {Workflows} from './Workflows'
import {useApp} from './domain'
import {useConversation} from './useConversation'

/**
 * Scheduled work is intentionally kept as a small page. Completed and
 * interrupted chat runs remain in the conversation where they were created.
 */
export function ScheduledTasks(){
 const folders=useFolders(false)
 const {data:d}=useApp()
 const chat=useConversation()
 const {visit}=useWorkspace()
 const [creating,setCreating]=useState(false),[revision,setRevision]=useState(0)
 function open(target:{channel:'chat'|'agent1688';thread:string;folder:string;profile:string}){
  const current=chat.index.find(item=>item.id===target.thread&&item.channel===target.channel&&item.profile===target.profile)
  if(!current?.running)rememberFolder(d.identity.id,target.folder)
  visit(current||{id:target.thread,channel:target.channel,profile:target.profile,title:'',updated_at:'',pinned_at:''})
 }
 return <>
  <WorkspaceTitle title="定时任务">
   <Btn variant="primary" onClick={()=>setCreating(true)}><Plus size={16}/>新建定时任务</Btn>
  </WorkspaceTitle>
  <div className="directory-body tasks-board scheduled-tasks-page">
   <Workflows folders={folders} search="" revision={revision} creating={creating}
    close={()=>setCreating(false)} open={target=>{setCreating(false);setRevision(v=>v+1);open(target)}}/>
  </div>
 </>
}
