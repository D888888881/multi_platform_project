import requests

def get_order_detail(order_id):
    cookies = {
        'gmp_trace': '98e0847aa18c41f7964a917c15700e9d',
        'gsp_trace': 'eb82547d793749c79c17fe4056b1ec11',
        '_ga': 'GA1.1.98653603.1760941244',
        'armorUuid': '2025102103070789cc725b3cd05b4c843aa19625feb6ca007000ecc5f5836500',
        'smidV2': '202510210307075b38a1e4bee6b3378034306c86dd994300d9e04a043184040',
        'gsfs_trace': '223c6111c20c42fcb998387fa61efac9',
        '_ga_BY7EZRXJL2': 'GS2.1.s1772253325$o485$g1$t1772253626$j60$l0$h0',
        '_ga_SJ3CWCK1VV': 'GS2.1.s1773048995$o384$g0$t1773048995$j60$l0$h0',
        '_ga_BY7EZRXJL2': 'GS2.1.s1779696532$o514$g0$t1779696532$j60$l0$h0',
        '_ga_ZN2BT0XLH6': 'GS2.1.s1779696532$o21$g0$t1779696532$j60$l0$h0',
        'zpnvSrwrNdywdz': 'center',
        'SITE_ID': '19affe72-c3bc-4ab6-9318-1a41c66a4c58',
        'accept-language': 'CN',
        'ssoEnvDevice': 'pc',
        'gsp_store_site': 'shein-mx',
        'spmpsite': 'blue',
        "site%5B'page_size'%5D": '10',
        'acw_tc': '0a1ec56a17823748637077444e002fb2cb1c7cc20d002389ae3536fa79e663',
    }

    headers = {
        'accept': '*/*',
        'accept-language': 'es-MX,es;q=0.9',
        'build-version': '2026-06-25 14:10',
        'content-type': 'application/json;Charset=utf-8',
        'origin-path': '/order副本-management/detail',
        'origin-url': 'https://sellerhub.shein.com/#/gsp/order-management/detail?id=3448362205&fallbackMenu=%2Fgsp%2Forder-management%2Flist',
        'priority': 'u=1, i',
        'referer': 'https://sellerhub.shein.com/',
        'sec-ch-ua': '"Not;A=Brand";v="99", "Google Chrome";v="139", "Chromium";v="139"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"Windows"',
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-origin',
        'uber-trace-id': 'ff33b4a6e33c17a6:ff33b4a6e33c17a6:0000000000000000:0',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36',
        'x-log-visitorid': 'juewHNJa4PO6koKOulO6A',
        'cookie': "gmp_trace=98e0847aa18c41f7964a917c15700e9d; gsp_trace=eb82547d793749c79c17fe4056b1ec11; _ga=GA1.1.98653603.1760941244; armorUuid=2025102103070789cc725b3cd05b4c843aa19625feb6ca007000ecc5f5836500; smidV2=202510210307075b38a1e4bee6b3378034306c86dd994300d9e04a043184040; gsfs_trace=223c6111c20c42fcb998387fa61efac9; _ga_BY7EZRXJL2=GS2.1.s1772253325$o485$g1$t1772253626$j60$l0$h0; _ga_SJ3CWCK1VV=GS2.1.s1773048995$o384$g0$t1773048995$j60$l0$h0; _ga_BY7EZRXJL2=GS2.1.s1779696532$o514$g0$t1779696532$j60$l0$h0; _ga_ZN2BT0XLH6=GS2.1.s1779696532$o21$g0$t1779696532$j60$l0$h0; zpnvSrwrNdywdz=center; SITE_ID=19affe72-c3bc-4ab6-9318-1a41c66a4c58; accept-language=CN; ssoEnvDevice=pc; gsp_store_site=shein-mx; spmpsite=blue; site%5B'page_size'%5D=10; acw_tc=0a1ec56a17823748637077444e002fb2cb1c7cc20d002389ae3536fa79e663",
    }

    params = {
        'id': order_id,
    }

    response = requests.get('https://sellerhub.shein.com/gsp/orderPlus/order/detail', params=params, cookies=cookies, headers=headers)
    print(response)
    return response.json()['info']