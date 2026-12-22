"""Synthetic replies from a model reading the images in sheet_samples.cjs."""
QUESTION="请按图做一份可编辑的 Excel，验收单算出金额和到货率，库位卡单独一页。"
QUESTION_AUTO="将这张库存表按原图导出 Excel，物料编码保留前导零。"


def forms():
    invoice=dict(name="到货验收单",image=1,grid="full",cells=[
        ["到货验收单"],
        ["物料编码","物料名称","采购",None,None,"验收",None],
        [None,None,"订购数","单价（元）","金额（元）","实收数","到货率"],
        ["0017","直管",8,12.5,None,6,None],
        ["0042","弯头",6,18.25,None,6,None],
        ["0100","密封圈",0,2.50,None,0,None],
        ["合计"],["收货人签字"]],
        merges=["A1:G1","A2:A3","B2:B3","C2:E2","F2:G2","A7:B7","A8:B8","C8:G8"],
        styles=[dict(range="A1:G8",align="center",size=12),
                dict(range="A1:G1",bold=True,size=16,fill="#173B60"),
                dict(range="A2:G3",fill="#DDEBF7"),dict(range="C3:G3",fill="#EDF4FC"),
                dict(range="A7:G7",fill="#E2EFDA"),dict(range="D4:E7",format="money"),
                dict(range="G4:G7",format="percent"),dict(range="A4:A6",format="text")],
        calculations=[dict(target="G7",op="divide",inputs=["F7","C7"]),
                      *[dict(target=k+"7",op="sum",inputs=[f"{k}4:{k}6"]) for k in "CEF"],
                      dict(target="E4:E6",op="multiply",inputs=["C4","D4"]),
                      dict(target="G4:G6",op="divide",inputs=["F4","C4"])])
    card=dict(name="库位卡",image=2,cells=[["库区","库位"],["甲区","A-01"],[None,"A-02"],["乙区","B-02"]],
              styles=[dict(range="A1:B4",align="center",size=12)])
    return dict(title="到货验收与库位",worksheets=[invoice,card])


def inventory():
    return dict(title="库存表",columns=["物料编码","仓库","结存"],rows=[["0017","一号仓",21],["0042","二号仓",16]])
