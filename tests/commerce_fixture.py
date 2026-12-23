"""Deterministic isolated MCP fixture, no provider accounts or network activity."""
import base64
from backend import commerce,merchant_tools
from backend.models import uid

class Sample:
    def __init__(self):
        self.active=True
        self.generation=uid()
        self.pending=None
        self.calls=[]
        self.problem=""
        self.message_examples=False
        self.ska_examples=False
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
            if name=="1688_query_shop_data":
                assert d["args"]["dataSource"]=="AD" and d["args"]["apiPath"] in ("/ad/customer","/ad/item","/ad/item/searchKeyword","/ad/crowd")
                q=d["args"]["params"]
                day=q["startDate"];i=int(shop[-1])
                base={"统计时间":day,"计划名称":"消防水箱 · 精准推广","解决方案名称":"实力展示","广告产品分类，按BP页面展示分类":"搜索推广",
                      "计划类型":1,"解决方案类型":2,"预算":200,"曝光量":500*i,"点击量":25*i,"消耗金额/元":60.12*i,
                      "询盘数量":3*i,"成交金额":990*i,"成交数量":i,"线索数量":3*i,
                      "收藏商品数量":1,"加入购物车数量":2,"旺旺询盘数":3*i,"表单询盘数":0,"电话询盘数":0,
                      "seller_user_id":"sensitive","buyer_name":"hidden","phone":"13800000000","secret":"hidden"}
                path=d["args"]["apiPath"]
                if self.ska_examples and i==1 and day=="20261215" and q["endDate"]=="20261221" and path in ("/ad/customer","/ad/crowd"):
                    out=[]
                    for date in range(15,22):
                        for sid,spend,clicks,total in [(123001,90,15,3),(123002,60,6,1)]:
                            if path=="/ad/customer":
                                out.append(base|{"统计时间":"202612"+str(date),"消耗金额/元":spend,"点击量":clicks,
                                    "询盘数量":total,"计划名称":"个性模式方案","解决方案名称":"个性模式方案",
                                    "广告产品分类，按BP页面展示分类":"SKA专属定制方案","解决方案类型":34})
                            else:
                                out.append({"统计时间":"202612"+str(date),"消耗":spend,"点击pv":clicks,"询盘uv":900,
                                    "ID类型":"campaign","标签类型":"TOTAL","解决方案类型":34,
                                    "计划ID/解决方案ID":sid+10,"解决方案ID":sid})
                elif path=="/ad/customer":
                    out=[base,base|{"计划名称":"保温工程 · 场景推广","预算":120,"消耗金额/元":15.31*i,"曝光量":400*i,"点击量":10*i,"询盘数量":0,"成交金额":0,"成交数量":0},
                         base|{"计划名称":"消防水箱 · 精准推广","预算":100,"消耗金额/元":20.02*i,"曝光量":100*i,"点击量":5*i,"询盘数量":1,"成交金额":0,"成交数量":0}]
                elif path=="/ad/item":
                    out=[base|{"商品ID":123456789012345678+k,"商品标题":"模拟不锈钢保温水箱 "+str(k+1)} for k in range(31)]
                elif path=="/ad/item/searchKeyword":
                    out=[base|{"关键词":word,"商品ID":int(q.get("offer_id","9876543210"))} for word in ("保温水箱","水箱供应商","不锈钢储水箱")]
                else:
                    out=[base|{"计划ID/解决方案ID":123456789012345678,"解决方案ID":206,"ID类型":q["id_type"],"标签类型":q["tag_type"],
                         "标签名字":"江苏" if q["tag_type"]=="prov" else "新买家","曝光pv":100,"点击pv":12,"消耗":23.45,"询盘uv":8}]
                return {"data":out,"success":True}
            if name=="get_traffic_structure":
                return {"date_range":{"start":"2026-12-14","end":"2026-12-20"},"traffic":{"sources":[
                    {"name":"搜索","cate":"市场","visitors":300*int(shop[-1]),"ratio":.6},{"name":"首页推荐","cate":"市场","visitors":200,"ratio":.4}],
                    "top_search_keywords":[{"keyword":"消防水箱","visitors":36}],"new_visitor_ratio":.66,"bounce_rate":.23,"avg_page_per_visit":3.4}}
            if name=="get_traffic_trend":
                return [{"日期":"202612"+str(i),"uv":i*7,"pv":i*12,"UVCTR":6} for i in range(13,21)]
            if name=="get_core_metrics":
                return dict(core_metrics=[dict(metric_name="访客数",metric_code="visitor",my_value=123,peer_avg=100)],trend={})
            if name=="get_traffic_overview":return [{"period":"当日","ds":d["args"]["query_date"].replace("-",""),"uv":11,"pv":92},{"period":"前一天","ds":"20261201","uv":1000}]
            if name=="get_channel_traffic":
                return [{"period":"当日","ds":d["args"]["query_date"].replace("-",""),"广告渠道点击":5,"搜索渠道uv":8,"广告渠道uv":3}]
            if name==merchant_tools.PRODUCTS:
                return [dict(total_item_cnt=320+int(shop[-1]),total_uv=5702,total_buyer_cnt=72,total_pay_amt=138500,
                    has_sales_cnt=100,low_sales_cnt=62,mid_sales_cnt=21,high_sales_cnt=17,phone="sensitive",sellerId=12)]
            if name==merchant_tools.COUNT:return [dict(itm_cnt_1d=90)]
            if name==merchant_tools.DIRECT["daily_trade"] and d["args"]["query_date"]=="2026-12-20":
                return [{"日期":"20261220","当日询盘数":{"1":6,"2":5,"3":4}[shop[-1]]}]
            if name in ("inquiry_data_batch_query","customer_list"):
                qty={"1":5,"2":5,"3":3}[shop[-1]]
                names=["云海采购01","testBuyer_02","青禾工程采购","远山设备_4","东辰商贸05"][:qty]
                keys=["LOGINID_"+base64.b64encode(n.encode("utf8")).decode("ascii")+"_LOGINID" for n in names]
                if name=="customer_list":
                    filters=d["args"]["filters"]
                    assert [x["op"] for x in filters]==[">=","<"] and all(x["field"]=="last_inquiry_time" for x in filters)
                    assert d["args"]["pageNum"]==1
                    date=filters[0]["value"][:10]
                    return dict(success=True,data=[dict(buyerNick=x,first_chat_time=date+" 08:00:00",lastInquiryTime=date+" 10:15:20",sellerId=123400+int(shop[-1]),
                                                        phone="13800000000") for x in keys],total=qty,totalPage=1,pageNo=1)
                ds=d["args"]["ds"]
                stamp=ds[:4]+"-"+ds[4:6]+"-"+ds[6:]
                def record(i,key):
                    hm=f"{8+i:02}:15:"
                    msg=(stamp+' '+hm+'08 买家：我在看这个商品：{"商品标题":"模拟消防水箱","商品id":1234567}\n'
                         +stamp+' '+hm+'09 买家：请问有现货吗？电话 13800000000\n'
                         +stamp+' '+hm+'12 客服：可以按尺寸报价。')
                    if i==1:
                        msg+=("\n"+stamp+" "+hm+"14 客服：https://img.alicdn.com/imgextra/demo/junru-logo.jpg?sample=1&preview=standalone")
                    if self.message_examples and i==2:
                        lines=[("14","买家","需要定制"),("15","客服","请问需要哪种尺寸？"),("16","买家","按两米算"),
                               ("17","客服","好的"),("18","客服","地址在哪里呢"),("19","买家","送到样品仓库"),
                               ("20","客服","我查一下运费"),("21","客服","139****0123"),("22","买家","收到"),
                               ("23","客服","请核对尺寸"),("23","客服","以最后一版为准")]
                        for second,actor,line in lines:
                            msg+="\n"+stamp+" "+hm+second+" "+actor+"："+line
                    payload={"日期":ds,"买家名":key,"对话":msg,"对话总数":qty,"当前对话最后接待的客服名":"private_staff"}
                    return dict(dialogueComplete=True,dialogueOffset=0,inquiry_data=repr(payload),idx=str(i+1))
                result=dict(ds=ds,hasMore=False,inquiries=[record(i,x) for i,x in enumerate(keys)],total=qty,failedIdxs=[],returnedCount=qty)
                return dict(response=dict(success=True,data=dict(success=True,data=result)))
            if name in merchant_tools.DIRECT.values():return dict(success=True,data=dict(visitors=420,buyer_name="sensitive",email="hidden",buyer_id=91))
            return dict(success=True,data=dict(updated=1,private_note="sensitive"))
        raise AssertionError(op)
    def install(self):
        commerce.installed=lambda:True
        commerce.rpc=self.dispatch
        merchant_tools.CACHE.clear()
        self.active=False
