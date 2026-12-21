"""Deterministic isolated MCP fixture, no provider accounts or network activity."""
from backend import commerce,merchant_tools
from backend.models import uid

class Sample:
    def __init__(self):
        self.active=True
        self.generation=uid()
        self.pending=None
        self.calls=[]
        self.problem=""
        self.rows={("sample-shop-"+str(i)):dict(company="模拟"+name+"有限公司",title="",seller=i<4)
                   for i,name in enumerate(("君如","君梦","智洁","非商家"),1)}
        self.tools=[dict(name=n,description=t,readonly=r,schema=dict(type="object",properties=p,required=list(p)))
          for n,t,r,p in [
           (merchant_tools.PRODUCTS,"商品概况",True,{}),
           (merchant_tools.COUNT,"近一日商品数",True,{}),
           (merchant_tools.SELLER,"核对当前账号是否为商家",True,{}),
           (merchant_tools.DIRECT["daily_trade"],"查询交易日报",True,{"query_date":{"type":"string"}}),
           (merchant_tools.DIRECT["daily_traffic"],"查询流量日报",True,{"query_date":{"type":"string"}}),
           (merchant_tools.DIRECT["daily_users"],"查询买家日报",True,{"query_date":{"type":"string"}}),
           ("sample_1688_plan","调整模拟投放预算",False,{"budget":dict(type="number",minimum=0)}),
           ("sample_message","模拟客户消息",True,{"name":dict(type="string")}),
           ("start_ali1688_auth","平台授权",False,{}),
           ("1688_query_shop_data","通用服务",True,{})]]
    def dispatch(self,op,**d):
        if op=="status":return dict(available=True,configured=self.active,generation=self.generation)
        if op=="start":
            self.pending=dict(flow=uid(),owner=d["owner"],kind=d["kind"])
            return dict(flow=self.pending["flow"],kind=d["kind"],url="https://www.accio.com/login" if d["kind"]=="login" else "https://member.1688.com/auth/oauth2/authorize")
        if op in ("cancel","poll"):
            if not self.pending or any(d[k]!=self.pending[k] for k in ("owner","flow")):raise commerce.fault("STALE")
            kind=self.pending["kind"];self.pending=None
            if op=="cancel":return dict(status="cancelled")
            self.active=True
            if kind=="login":self.generation=uid()
            if kind=="store":self.rows["sample-shop-5"]=dict(company="模拟华南分公司",title="华南二店",seller=True)
            return dict(status="done",kind=kind,generation=self.generation)
        if not self.active:raise commerce.fault("LOGIN_REQUIRED")
        assert self.generation==d["generation"]
        if op=="accounts":
            return [dict(key=k,company=a["company"],title=a["title"]) for k,a in self.rows.items()]
        if op=="catalog":return self.tools
        if op=="call":
            name=d["name"];shop=d.get("shop")
            if name==merchant_tools.SELLER:return dict(success=True,data=dict(value=self.rows[shop]["seller"]))
            self.calls.append(d)
            if self.problem:raise commerce.fault(self.problem)
            if name==merchant_tools.PRODUCTS:
                return [dict(total_item_cnt=320+int(shop[-1]),total_uv=5702,total_buyer_cnt=72,total_pay_amt=138500,
                    has_sales_cnt=100,low_sales_cnt=62,mid_sales_cnt=21,high_sales_cnt=17,phone="sensitive",sellerId=12)]
            if name==merchant_tools.COUNT:return [dict(itm_cnt_1d=90)]
            if name in merchant_tools.DIRECT.values():return dict(success=True,data=dict(visitors=420,buyer_name="sensitive",email="hidden",buyer_id=91))
            return dict(success=True,data=dict(updated=1,private_note="sensitive"))
        raise AssertionError(op)
    def install(self):
        commerce.installed=lambda:True
        commerce.rpc=self.dispatch
        merchant_tools.CACHE.clear()
        self.active=False
