export class APIError extends Error { constructor(message:string, public status:number, public details:any = {}) { super(message) } }
let csrf = ''
export function setCsrf(value: string) { csrf = value }
export function getCsrf(): string { return csrf }
export async function request<T = any>(path: string, init: RequestInit = {}): Promise<T> {
 const headers = new Headers(init.headers)
 if (init.body && !(init.body instanceof Blob) && !(init.body instanceof ArrayBuffer)) headers.set('Content-Type', 'application/json')
 if (init.method && !['GET','HEAD'].includes(init.method.toUpperCase())) headers.set('X-CSRF-Token', csrf)
 const response = await fetch('/api/v1' + path, {...init,headers,credentials:'same-origin'})
 if (response.status === 401 && path !== '/login') window.dispatchEvent(new CustomEvent('session-expired'))
 const body = await response.text()
 let result: any = {}
 try { result = body ? JSON.parse(body) : {} } catch { if (!response.ok) throw new Error(body.slice(0, 300) || '服务器响应无效'); return body as T }
 if (!response.ok) throw new APIError(result.error || result.message || `请求失败 (${response.status})`, response.status, result)
 return result as T
}
export const get = <T = any>(path: string) => request<T>(path)
export const post = <T = any>(path: string, data: unknown = {}) => request<T>(path, {method:'POST',body:JSON.stringify(data)})
export const del = <T = any>(path: string) => request<T>(path,{method:'DELETE'})
export const query = (values: Record<string, unknown>) => new URLSearchParams(Object.entries(values).filter(([,v])=>v !== undefined && v !== null).map(([k,v])=>[k,String(v)])).toString()
