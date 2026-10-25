/** Parse local clipboard text without persisting subscription URLs or credentials. */
export function subscriptionLink(value:string):{url:string,name:string}{
 let link:URL
 try{link=new URL(value.trim())}catch{throw new Error('请输入 HTTP / HTTPS 订阅链接，或 Clash 导入链接')}
 let name=''
 if(!['https:','http:'].includes(link.protocol)){
  const action=(link.hostname||link.pathname).replace(/^\/+|\/+$/g,'').toLowerCase()
  if(!['clash:','clash-verge:','clash-meta:','mihomo:'].includes(link.protocol)||action!=='install-config')throw new Error('此导入链接不受支持，请使用 HTTP / HTTPS 或 Clash install-config 链接')
  name=(link.searchParams.get('name')||'').trim()
  let source=link.searchParams.get('url')||''
  // Some clients wrap an already escaped URL in the install link.
  for(let attempt=0;attempt<2&&!/^https?:\/\//i.test(source);attempt++){
   try{const decoded=decodeURIComponent(source);if(decoded===source)break;source=decoded}catch{break}
  }
  try{link=new URL(source)}catch{throw new Error('Clash 导入链接中没有有效的订阅地址')}
 }
 if(!['https:','http:'].includes(link.protocol)||!link.hostname)throw new Error('订阅地址必须使用 HTTP / HTTPS')
 return {url:link.href,name:Array.from(name||link.hostname).slice(0,80).join('')}
}
