from  get_goods_id import get_goods_id
from get_order_detail import get_order_detail
from get_order_information import get_order_info



def main():
    # 获取商品ID
    goods_id_list = get_goods_id()
    print("商品ID:", goods_id_list)

    # # 获取订单详情
    # order_detail = get_order_detail(goods_id)
    # print("订单详情:", order_detail)

    # # 获取订单信息
    # order_info = get_order_info(goods_id_list)
    # print("订单信息:", order_info)



if __name__ == '__main__':
    main()