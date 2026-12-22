"""Synthetic model calls for plain text and sample pictures in sheet_samples.cjs."""
QUOTE="给我一份可编辑的报价单。编号 001 的样品，8 件，每件 25 元，小计跟着数量变。"
REVISED_QUOTE="单价改成 30 元，另加一笔 12 元的包装费。发我更新后的文件。"


def quotation():
    return dict(title="样品报价单",worksheets=[dict(name="报价单",
        cells=[["样品报价单"],["编号","品名","数量","单价（元）","小计（元）"],["001","样品",8,25,None]],
        merges=["A1:E1"],styles=[dict(range="A1:E1",align="center",bold=True,size=15),
            dict(range="A2:E2",fill="#E3F3F1",bold=True),dict(range="D3:E3",format="money")],
        calculations=[dict(target="E3",op="multiply",inputs=["C3","D3"])])])


def revised_quotation():
    page=quotation()["worksheets"][0]
    page["cells"][2][3]=30
    page["cells"].extend([[None,"包装费",1,12,None],["合计",None,None,None,None]])
    page["calculations"]=[dict(target="E3:E4",op="multiply",inputs=["C3","D3"]),
                          dict(target="E5",op="sum",inputs=["E3:E4"])]
    page["styles"].extend([dict(range="D4:E5",format="money"),dict(range="A5:E5",bold=True)])
    return dict(title="样品报价单更新版",worksheets=[page])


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
