# import requests
# import json
#
#
# headers = {
#     "accept": "*/*",
#     "accept-language": "es-MX,es;q=0.9",
#     "content-type": "application/json",
#     "origin": "https://seller-mx.tiktok.com",
#     "priority": "u=1, i",
#     "referer": "https://seller-mx.tiktok.com/order?selected_sort=6&tab=all&time_order_created[]=1780466400000&time_order_created[]=1780639199999",
#     "sec-ch-ua": "\"Chromium\";v=\"142\", \"Google Chrome\";v=\"142\", \"Not_A Brand\";v=\"99\"",
#     "sec-ch-ua-mobile": "?0",
#     "sec-ch-ua-platform": "\"Windows\"",
#     "sec-fetch-dest": "empty",
#     "sec-fetch-mode": "cors",
#     "sec-fetch-site": "same-origin",
#     "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
#     "x-tt-oec-region": "MX"
# }
# cookies = {
#     "tt_ticket_guard_client_web_domain": "2",
#     "_ga": "GA1.1.535445432.1754302765",
#     "_tt_enable_cookie": "1",
#     "_ttp": "30onOuV8wbMUuGLLqCgThrLcuNH.tt.1",
#     "FPID": "FPID2.2.1SFKS2IctBtgNHBv6h5FbWVtAUIbQENqV2AqiZMaYAo%3D.1754302765",
#     "_fbp": "fb.1.1754302765443.1770506498",
#     "SHOP_ID": "7459955090896488208",
#     "d_ticket_tiktokseller": "a991b328d13ff09015a90b8ae9a1ebad5c13c",
#     "csrftoken": "rZwYWYVraNAAPcdvOhnSYt05dqvOtmnq",
#     "tta_attr_id_mirror": "0.1756542818.7544293958430195728",
#     "sid_guard": "15cdfa8ff8d71c5edab1c83b3e11844d%7C1756980674%7C15552000%7CTue%2C+03-Mar-2026+10%3A11%3A14+GMT",
#     "store-idc": "alisg",
#     "tt-target-idc": "useast1a",
#     "tt-target-idc-sign": "DKtx2jo7GsVobD1957JN_L4EWXbCmPH9i4cZLLe2nGwmZDLdNOSeMLIEfB41mGBeDx21kS9J5cRAr7Ci1XeKc-Oo3xHG8XIFp856Vh-HcqfNOK10bl0JQZQEsuvSzICdgdvp2N3uMVNm-DctiLkeWRjEXS531V5-f73WHfxPz_1MmGSr4UHQlblBmNl5E5sgJ7pwq9ptM_6w4XEOuct-Vc6fDcGgWiLOu1GQBzCM9P5-SBR9RqSfUot_CaNMFxlatKy9pDwDux56aKPZtuXR9hNcpUrr7CNIY5TplzGaS3898q3y1h-xlGR5Zuh60wT2BcXsN50yxKsLo1DmVSkDN5oTQyGlvaORC3JP11M94Fi9CYuj-zbUO5zOxP-Pu2WRWxzQwTwiCnWFnbQYwP29DFWG7ppGyEb5BbCjJ2Qbo3K1EBLRGz-gd7b7zoe9GWP85pqyCOaJs64Qz3CHX5OQzlhRmbrQ6ZJubB4saNPd0LXop5xaXarxFhf86uA7MRf4",
#     "d_ticket_ads": "f29d425d108ec1684ea5827714d91daf5c13c",
#     "_tt_ticket_crypt_doamin": "2",
#     "store-country-sign": "MEIEDMyrmjnXGT0-YM2c2gQg0SvgWTPRvTSfi48FNQ-KLF7x4RCQQ9-y7jf03kQ4DbIEEOyrM7UwRGg_k5AkfQTZagk",
#     "gs_seller_type_for_report": "pop",
#     "ATLAS_LANG": "zh-CN",
#     "tta_attr_id": "0.1770635483.7604821312543965202",
#     "_gtmeec": "e30%3D",
#     "pre_country": "MX",
#     "FPAU": "1.2.368496990.1778581890",
#     "ttcsid_C97F14JC77U63IDI7U40": "1781503460125::w_eyW_08yKK9ffi21zx_.25.1781503485651.1",
#     "_ga_HV1FL86553": "GS2.1.s1781503470$o28$g1$t1781503511$j19$l0$h1140786265",
#     "_ga_Y2RSHPPW88": "GS2.1.s1781503470$o28$g1$t1781503511$j19$l0$h124790269",
#     "i18next": "zh-CN",
#     "sid_guard_ads": "78edb6fce22cfdb35bcee140a983bb4c%7C1781689918%7C259200%7CSat%2C+20-Jun-2026+09%3A51%3A58+GMT",
#     "passport_csrf_token": "35038d7e1697ff084e4ef5ff05374d3d",
#     "passport_csrf_token_default": "35038d7e1697ff084e4ef5ff05374d3d",
#     "sessionid_tiktokseller": "dea55d8f8ffb4bf174213ecfdc32ea39",
#     "sessionid_ss_tiktokseller": "dea55d8f8ffb4bf174213ecfdc32ea39",
#     "uid_tt_tiktokseller": "0c589e3198b6f53c1b536b613b3d0c83200390e67de3ce813091446e313e1c23",
#     "uid_tt_ss_tiktokseller": "0c589e3198b6f53c1b536b613b3d0c83200390e67de3ce813091446e313e1c23",
#     "sid_tt_tiktokseller": "dea55d8f8ffb4bf174213ecfdc32ea39",
#     "oec_seller_id_unified_seller_env": "7496053115007962109",
#     "app_id_unified_seller_env": "4068",
#     "global_seller_id_unified_seller_env": "7496053115007962109",
#     "lang_type": "en",
#     "_m4b_theme_": "new",
#     "test_flag": "0",
#     "sid_ucp_v1_tiktokseller": "1.0.1-KDdjZmQ3YzcwYjc2YzBlMzlkMjcyYzYzNGJmZTMyZTMwZjg4MTNhYTgKHAiIiKjg0P_vwmcQ7K7z0QYY5B8gDDgBQOsHSAQQAxoCbXkiIGRlYTU1ZDhmOGZmYjRiZjE3NDIxM2VjZmRjMzJlYTM5Mk4KIOpRrMKsE2-2uydAlFAo_ZME3HKXNhmghpvh9_o7lFddEiDllvYnOIQ9qJCn_zNDNcQGxjwTZJGWWJVlh6krO9XKZhgCIgZ0aWt0b2s",
#     "sid_guard_tiktokseller": "dea55d8f8ffb4bf174213ecfdc32ea39%7C1782372204%7C259200%7CSun%2C+28-Jun-2026+07%3A23%3A24+GMT",
#     "goofy_grayscale_uid": "f3659894f8b72f7a50af943103a35e54",
#     "ssid_ucp_v1_tiktokseller": "1.0.1-KDdjZmQ3YzcwYjc2YzBlMzlkMjcyYzYzNGJmZTMyZTMwZjg4MTNhYTgKHAiIiKjg0P_vwmcQ7K7z0QYY5B8gDDgBQOsHSAQQAxoCbXkiIGRlYTU1ZDhmOGZmYjRiZjE3NDIxM2VjZmRjMzJlYTM5Mk4KIOpRrMKsE2-2uydAlFAo_ZME3HKXNhmghpvh9_o7lFddEiDllvYnOIQ9qJCn_zNDNcQGxjwTZJGWWJVlh6krO9XKZhgCIgZ0aWt0b2s",
#     "tt_session_tlb_tag_tiktokseller": "sttt%7C4%7C3qVdj4_7S_F0IT7P3DLqOf________-sZ4Aor14CfElUsUKa9HAeG_mMjFdyn3IfI3YIKX4sPuA%3D",
#     "odin_tt": "be0cd222ba95bacd728228c89b9c12e84a23ec2d9a5db9c434fde52affaeca349abe2c291e0a37c0418c039822c91fbddf0150a94c616b733d4ecf48374b3f03",
#     "ttcsid_CMSS13RC77U1PJEFQUB0": "1782372230460::AvEhrRPwV4uYQcdd6tSD.116.1782374017119.1",
#     "ttcsid": "1782372230461::emCRy_-ZjLcgJW35WfIC.351.1782374017119.0::1.1786654.36517::1821332.4.47.796::0.0.0",
#     "_ga_BZBQ2QHQSP": "GS2.1.s1782372228$o270$g1$t1782374052$j26$l0$h1758322693",
#     "UNIFIED_SELLER_TOKEN": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJVc2VySWQiOjc0NTk1Nzk0NTEzNTg3MDg3NDQsIkdsb2JhbFNlbGxlck1hcCI6eyI3NDk2MDUzMTE1MDA3OTYyMTA5Ijp7IlNlbGxlcnMiOlt7IlNlbGxlcklEIjo3NDk2MDUzMTE1MDA3OTYyMTA5LCJJTVNob3BJRCI6NzQ1OTk1NTA5MDg5NjQ4ODIwOCwiSU1DdXN0b21lclNlcnZpY2VJRCI6NzQ1OTk1NTEyMTQ0Nzg4MDQ2NSwiU2hvcFJlZ2lvbiI6Ik1YIiwiSXNBY3Jvc3MiOmZhbHNlfV19fSwiZXhwIjoxNzgyNDY5MTcyLCJuYmYiOjE3ODIzODE3NzJ9.X4yr-5FLMmLP9DptUyLVuz6P_czP4O0TIIyxsaOrtQw",
#     "SELLER_TOKEN": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJVc2VySWQiOjc0NTk1Nzk0NTEzNTg3MDg3NDQsIk9lY1VpZCI6NzQ5NjA1MzExNTAwNzk2MjEwOSwiT2VjU2hvcElkIjo3NDk2MDUzMTE1MDA3OTYyMTA5LCJTaG9wUmVnaW9uIjoiIiwiR2xvYmFsU2VsbGVySWQiOjc0OTYwNTMxMTUwMDc5NjIxMDksIlNlbGxlcklkIjo3NDk2MDUzMTE1MDA3OTYyMTA5LCJleHAiOjE3ODI0NjkxNzIsIm5iZiI6MTc4MjM4MTc3Mn0.db72iU5YQSoLYInpAQJvEjf5PmMfKex1LCIs9xV3AjY",
#     "s_v_web_id": "verify_mqubpeaa_sa0bgl6l_DdwA_4whT_9rOr_ugGL1foddIIy",
#     "ttwid": "1%7ClmR-bZ2-Z1H8JYfdzmssZoWWs6srfMBa4RJlVxFqOso%7C1782446620%7C2080eca3744498476aca91f8132c18595bc80b12c76d4faf5da2d6d5807c3d1e",
#     "tt_ticket_guard_client_data": "eyJ0dC10aWNrZXQtZ3VhcmQtdmVyc2lvbiI6MiwidHQtdGlja2V0LWd1YXJkLWl0ZXJhdGlvbi12ZXJzaW9uIjoxLCJ0dC10aWNrZXQtZ3VhcmQtc2NlbmUiOiJ0dF9zZWxsZXIiLCJ0dC10aWNrZXQtZ3VhcmQtb3JpZ2luLWNyeXB0Ijoie1wiZWNfcHJpdmF0ZUtleVwiOlwiLS0tLS1CRUdJTiBQUklWQVRFIEtFWS0tLS0tXFxuTUlHSEFnRUFNQk1HQnlxR1NNNDlBZ0VHQ0NxR1NNNDlBd0VIQkcwd2F3SUJBUVFnakdoL2RTdldpcWxyTjlLaFFBN0ZWOVZKUFBYZFVZVS9uQktBOWJpenhpK2hSQU5DQUFRZzRnb2E1MGQwUndEd2dnY1QrRnFkcGRsTEZGNzQvQ3RKZ2ZKK0l5bG1jL2ZtN0w2U0xFUzEwSnloN3NGelNhVGFRRnBNRE5CRFgzNFg5UVhuQUljelxcbi0tLS0tRU5EIFBSSVZBVEUgS0VZLS0tLS1cIixcImVjX3B1YmxpY0tleVwiOlwiLS0tLS1CRUdJTiBQVUJMSUMgS0VZLS0tLS1cXG5NRmt3RXdZSEtvWkl6ajBDQVFZSUtvWkl6ajBEQVFjRFFnQUVJT0lLR3VkSGRFY0E4SUlIRS9oYW5hWFpTeFJlK1B3clNZSHlmaU1wWm5QMzV1eStraXhFdGRDY29lN0JjMG1rMmtCYVRBelFRMTkrRi9VRjV3Q0hNdz09XFxuLS0tLS1FTkQgUFVCTElDIEtFWS0tLS0tXCIsXCJlY19jc3JcIjpcIlwifSIsInR0LXRpY2tldC1ndWFyZC1wdWJsaWMta2V5IjoiQkNEaUNocm5SM1JIQVBDQ0J4UDRXcDJsMlVzVVh2ajhLMG1COG40aktXWno5K2JzdnBJc1JMWFFuS0h1d1hOSnBOcEFXa3dNMEVOZmZoZjFCZWNBaHpNPSIsInR0LXRpY2tldC1ndWFyZC13ZWItdmVyc2lvbiI6MX0%3D",
#     "oec_lucifer": "AQEBAGCG06h8R2WEAHDOf1PNJjLhXhaKpYix+NffpvOvS0q9+fJQAfwAsoiDUphgXmiZI8FHH/D1SKSY/vha8PTMd+kOj3hOuMMe",
#     "msToken": "pHD31bx0jhjQmCl5ahbB_EjEYohe2KCZysWqK4AxufYS-qDZ89gzb7xjzxSCFJYP3X1BborhsaYEUugVFBFV9SNN70nNNABSlllm551GPnHU-5YFR6xE_5-BdGlGHvpBrePlEnA=",
#     "user_oec_info": "0a53e3000f5c66e04222c837e81043a1836757679074dd4be0b414fefa2957895c5d109d620e83fdd4f63d968c5deee73e033cef177d93ed81229258dcad2bba517d02b9e7531f25fffc3447729d65ada7236b08c41a490a3c000000000000000000005096d6d93164fed9bf4ac7ed4b4644ae00212598f1536608e4c006b8446149702545a0a5a730519939365dbd1f38d8234607109098950e1886d2f6f20d220104a33a6c80"
# }
# url = "https://seller-mx.tiktok.com/api/fulfillment/order/list"
# params = {
#     "locale": "zh-CN",
#     "language": "zh-CN",
#     "oec_seller_id": "7496053115007962109",
#     "seller_id": "7496053115007962109",
#     "aid": "4068",
#     "app_name": "i18n_ecom_shop",
#     "fp": "verify_mqubpeaa_sa0bgl6l_DdwA_4whT_9rOr_ugGL1foddIIy",
#     "device_platform": "web",
#     "cookie_enabled": "true",
#     "screen_width": "2560",
#     "screen_height": "1440",
#     "browser_language": "es-MX",
#     "browser_platform": "Win32",
#     "browser_name": "Mozilla",
#     "browser_version": "5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
#     "browser_online": "true",
#     "timezone_name": "America/Mexico_City",
#     "X-Tts-Oec-Bsid": "9a8c00004e20271000000fe44e200000019f0229c45a000001127f97c102e868a3f92c7d0b4e8165a3a3a2a3a2a2a2a33338d36d19eb6e12396ccb6ac6e03b42816fbe5d04e67b543675b8e4a5932ea7a11f964040640b4fa3eeefe8deff2333990d0b880000021e6b5ccc3c07004b010101006086d3a87c4765840070ce7f53cd2632e15e168aa588b1f8d7dfa6f3af4b4abdf9f25001fc00b288835298605e689923c1471ff0f548a498fef85af0f4cc77e90e8f784eb8c31e"
# }
# data = {
#     "search_condition": {
#         "condition_list": {
#             "time_order_created": {
#                 "value": [
#                     "1780466400000",
#                     "1780639199999"
#                 ]
#             }
#         }
#     },
#     "offset": 0,
#     "count": 50,
#     "sort_info": "6",
#     "search_cursor": "",
#     "pagination_type": 0
# }
# data = json.dumps(data, separators=(',', ':'))
# response = requests.post(url, headers=headers, cookies=cookies, params=params, data=data)
#
# print(response.text)
# print(response)
# # for item in response.json()['data']['main_orders']:
# #     print(item)







#tk-6
import requests
import json


headers = {
    "accept": "*/*",
    "accept-language": "es-MX,es;q=0.9",
    "content-type": "application/json",
    "origin": "https://seller-mx.tiktok.com",
    "priority": "u=1, i",
    "referer": "https://seller-mx.tiktok.com/order?selected_sort=6&tab=all&time_order_created[]=1780293600000&time_order_created[]=1780552799999",
    "sec-ch-ua": "\"Chromium\";v=\"142\", \"Google Chrome\";v=\"142\", \"Not_A Brand\";v=\"99\"",
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": "\"Windows\"",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "x-tt-oec-region": "MX"
}
cookies = {
    "_ga": "GA1.1.529275082.1747456268",
    "_fbp": "fb.1.1747456269147.1999615801",
    "_gtmeec": "e30%3D",
    "_tt_enable_cookie": "1",
    "_ttp": "2xCyIMacBwkKgDuWtScHb7lttA6.tt.1",
    "tt_ticket_guard_client_web_domain": "2",
    "FPID": "FPID2.2.BCxqZbJx58h0Gvlb9fET60tHdL%2BK4ldzfT0EV2J%2Fx6Q%3D.1747456268",
    "store-country-code": "mx",
    "store-country-code-src": "uid",
    "tt-target-idc": "useast1a",
    "d_ticket_ads": "4d206bda304c57f8a17937922c6a0b5557774",
    "SHOP_ID": "7507051190308439825",
    "csrftoken": "9fAzeErfLGB8Ycy6OYQrPavrfkqekW7g",
    "pre_country": "MX",
    "tta_attr_id_mirror": "0.1756716255.7545038861999865873",
    "sid_guard": "83728e449d0203056d6fcb51c9ab2500%7C1757038082%7C15551999%7CWed%2C+04-Mar-2026+02%3A08%3A01+GMT",
    "store-idc": "alisg",
    "tt-target-idc-sign": "fNMc2esmcJQhk3m3CCC1RqHW-WeLR02anHXS3ssnU3HtexdiNoggSmUQzNd98gw-wB8oAPTWo8AxO03W5qKWrsW2PfGilc8WpxRuolDTIdlQ8Hu7LrZj8ouhYX0_JcPdq-PT2_53FCg4gTWG5bK8gpO9jBsZq-ncV7nQPrmyH_ezwEkBdn9UwTNCGs5mbs6fny9p5STlJpgWd5ZXGgqAF-MGojIJOvWIiEDVvgN_8GLZZXyUc_8hWg0BHhAeVVsx3sJajGwPMpO96xx0QEFj6SirkzZ5uasw_xHFgwiuzEVDwwqcJcdgEp6O_FqOTJUVsKG7KDPLi-twqxF5AdOiZdDTX8exw9CzKu6Dq6Q4zdFQwkXkpe8E3gRHuRGsMDF10xnEXC0k0tEsvvkg6txoaVQglICWCP0rICzcq5ePxAwr_YPRjVYyi9bmqDJl09N5bS0kqRYyas_l0cp0LP_S4G5xXs4WXHn9mNpRy_4SPS6WlUHhQLLvgS7MYKvil3J3",
    "store-country-sign": "MEIEDPWoi6ZuyExAj4BpbQQgZYw6ILmwv7_cc8SRI_1ynFVLtAYUHBA6mo0d1mpoN7MEEGo6_vY5trjsm3lC2KReGbk",
    "tta_attr_id": "0.1757640677.7549009219262021650",
    "_tt_ticket_crypt_doamin": "2",
    "_ga_NBFTJ2P3P3": "GS1.1.1764579649.1.0.1764579653.0.0.686770451",
    "ATLAS_LANG": "zh-CN",
    "FPAU": "1.2.178793861.1779516909",
    "i18next": "zh-CN",
    "passport_csrf_token_default": "3db4140c92178d7981bf9d9424fe72e7",
    "passport_csrf_token": "3db4140c92178d7981bf9d9424fe72e7",
    "gs_seller_type_for_report": "pop",
    "s_aio_client_id": "7624371883950669842",
    "cue_data_theme_setting": "light",
    "ttcsid_C97F14JC77U63IDI7U40": "1781574049727::o_g5oD2M9poPRv6qm0m3.20.1781574079422.1",
    "_ga_HV1FL86553": "GS2.1.s1781574047$o21$g1$t1781574085$j22$l0$h1256453992",
    "_ga_Y2RSHPPW88": "GS2.1.s1781574047$o21$g1$t1781574085$j22$l0$h636709302",
    "_ga_Q92CFLCSHE": "GS1.1.1782374203.24.0.1782374203.0.0.569742057",
    "ttcsid_CMSS13RC77U1PJEFQUB0": "1782385353365::3MemiVS6aov5Ujk65qn9.798.1782385389202.1",
    "ttcsid": "1782385353366::zEymkHcJ_L19o_HK0_-K.802.1782385389202.0::1.21056.28855::35828.7.826.535::0.0.0",
    "_ga_BZBQ2QHQSP": "GS2.1.s1782385351$o671$g1$t1782385393$j18$l0$h1849191750",
    "sid_guard_tiktokseller": "ed90f78d0234f62367e07fa645077857%7C1782385392%7C259199%7CSun%2C+28-Jun-2026+11%3A03%3A11+GMT",
    "oec_seller_id_unified_seller_env": "7496203036033255465",
    "app_id_unified_seller_env": "4068",
    "global_seller_id_unified_seller_env": "7496203036033255465",
    "SELLER_TOKEN": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJVc2VySWQiOjc1MDcwNDMzNjA5MDcwODQ4MTcsIk9lY1VpZCI6NzQ5NjIwMzAzNjAzMzI1NTQ2NSwiT2VjU2hvcElkIjo3NDk2MjAzMDM2MDMzMjU1NDY1LCJTaG9wUmVnaW9uIjoiIiwiR2xvYmFsU2VsbGVySWQiOjc0OTYyMDMwMzYwMzMyNTU0NjUsIlNlbGxlcklkIjo3NDk2MjAzMDM2MDMzMjU1NDY1LCJleHAiOjE3ODI3ODAwNjgsIm5iZiI6MTc4MjY5MjY2OH0.mNT0FTJMqEYBaVEVa-kIWRZ0kOE4mDIz_bqZAlBjPtY",
    "UNIFIED_SELLER_TOKEN": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJVc2VySWQiOjc1MDcwNDMzNjA5MDcwODQ4MTcsIkdsb2JhbFNlbGxlck1hcCI6eyI3NDk2MjAzMDM2MDMzMjU1NDY1Ijp7IlNlbGxlcnMiOlt7IlNlbGxlcklEIjo3NDk2MjAzMDM2MDMzMjU1NDY1LCJJTVNob3BJRCI6NzUwNzA1MTE5MDMwODQzOTgyNSwiSU1DdXN0b21lclNlcnZpY2VJRCI6NzUwNzA1MTE5NzI1ODM2ODc4NSwiU2hvcFJlZ2lvbiI6Ik1YIiwiSXNBY3Jvc3MiOmZhbHNlfV19fSwiZXhwIjoxNzgyNzgwMDY4LCJuYmYiOjE3ODI2OTI2Njh9.2H32Whd_hYQi-E_KvxVnwVueslFZV06bA4hU-n1k6GQ",
    "s_v_web_id": "verify_mr00n6rc_5UgwzLRN_QFPO_4dYw_8xdp_2Bf4AK4OPLxg",
    "msToken": "BVYffwzACQZnJWBzLgW1MFLv47cQ5UM0BYmJOGw8Fy0n5agtUuqDkyCe_TRyJNxPCEiyXZlxz-ryXkfpmskEecOS_nsN4pMSkW6R2V0JN5NzQawRHOxbuKNft0DgNwITtlQ17w4hBvMRdMdY-dH_cMCSJxaCz_Eb",
    "lang_type": "zh",
    "uid_tt_ads": "01924b58ae087b693c21045a987e302dbc4ec14ea5a9d582192048a9db818c60",
    "uid_tt_ss_ads": "01924b58ae087b693c21045a987e302dbc4ec14ea5a9d582192048a9db818c60",
    "sid_guard_ads": "11c9124446b78df112f7c912d9754336%7C1782713951%7C242783%7CThu%2C+02-Jul-2026+01%3A45%3A34+GMT",
    "sid_tt_ads": "11c9124446b78df112f7c912d9754336",
    "sessionid_ads": "11c9124446b78df112f7c912d9754336",
    "sessionid_ss_ads": "11c9124446b78df112f7c912d9754336",
    "tt_session_tlb_tag_ads": "sttt%7C1%7CEckSREa3jfES98kS2XVDNv________-p1tVRF7G5ce63ZgkKce-achhJ72PE7Q2nQdp6CSSRwU8%3D",
    "part": "stable",
    "odin_tt": "660256c89c10fe9b40eb55aa17798ad886cff72d08073ca851e7323c0d4b7cb98e5db7b050f317bc43c793942052d0d4856a39a962c1362422231dba89576f44",
    "ttwid": "1%7CkLuJ_EEceXMjb4L_sOkb_fEC7WDy6WXb4S-zLvYpJOs%7C1782727532%7C22e98411a0ef70da4f015137e9d19c6ce5449bacec5f291949d2005e0aad5b30",
    "tt_ticket_guard_client_data": "eyJ0dC10aWNrZXQtZ3VhcmQtdmVyc2lvbiI6MiwidHQtdGlja2V0LWd1YXJkLWl0ZXJhdGlvbi12ZXJzaW9uIjoxLCJ0dC10aWNrZXQtZ3VhcmQtcHVibGljLWtleSI6IkJDaXFKN0wwcFFQUk9KL29NRWJIdXV4S0xTSmNUTHFrTlRvaWtXVFZmOGxLaVZ3YzRNMzFKUXhUQ0IrZmVLOU9DbVNFRmQ5dndEeGI5aGpxSzgzQWJFND0iLCJ0dC10aWNrZXQtZ3VhcmQtd2ViLXZlcnNpb24iOjF9",
    "user_oec_info": "0a53d4c5e2a7354f0ab084f9d77da730aec05c25a6cd9a64b843f280257c72f659e712c6aca089c4790e06a80ebbec9acf368e15859915bebcd0ed0b7938bd04f7dfbf0c7d908678b1c4b1a09d0aa91be1943e6d761a490a3c0000000000000000000050991ffab56772c75d438e3ba3f5ac351ed789369a852db9cfa4f61577422d73455bfee104a48cf243656600113b54dab63710b9bc950e1886d2f6f20d2201045143cd98",
    "oec_lucifer": "AQEBAJYJVEkoVgO1LVP6FN9+pEEbQ8L1mcyAKihFMzdfdlmq/xl9JESZGPQD8qWodguwpTwU+t85NOckJVL6lR4tkeYccKg5BDgp"
}
url = "https://seller-mx.tiktok.com/api/fulfillment/order/list"
params = {
    "locale": "zh-CN",
    "language": "zh-CN",
    "oec_seller_id": "7496203036033255465",
    "seller_id": "7496203036033255465",
    "aid": "4068",
    "app_name": "i18n_ecom_shop",
    "fp": "verify_mr00n6rc_5UgwzLRN_QFPO_4dYw_8xdp_2Bf4AK4OPLxg",
    "device_platform": "web",
    "cookie_enabled": "true",
    "screen_width": "2560",
    "screen_height": "1440",
    "browser_language": "es-MX",
    "browser_platform": "Win32",
    "browser_name": "Mozilla",
    "browser_version": "5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "browser_online": "true",
    "timezone_name": "America/Mexico_City",
    "X-Tts-Oec-Bsid": "9a8c00004e20271000000fe44e200000019f12d8643b0000001651dbef0fd4aca3f92c7d0b4e8165a3a2a3a3a3a2a2a30c2d9b2b736c3a36dd5783e43ed980b2108e49f042343237e7287135a24ec4eafb7e907755fd97b138d1f289be8193cd1abd5b720000021e1a3e346a07004b0101010096095449285603b52d53fa14df7ea4411b43c2f599cc802a284533375f7659aaff197d24449918f403f2a5a8760bb0a53c14fadf3934e7242552fa951e2d91e61c70a839043829"
}
data = {
    "search_condition": {
        "condition_list": {
            "time_order_created": {
                "value": [
                    "1780293600000",
                    "1780552799999"
                ]
            }
        }
    },
    "offset": 0,
    "count": 20,
    "sort_info": "6",
    "search_cursor": "",
    "pagination_type": 0
}
data = json.dumps(data, separators=(',', ':'))
response = requests.post(url, headers=headers, cookies=cookies, params=params, data=data)


"""
"fp": "verify_mqzz6jd5_TXcOnP0K_wIyz_4YbD_92Qr_LVTSusxYdCfF",
"s_v_web_id": "verify_mqzz6jd5_TXcOnP0K_wIyz_4YbD_92Qr_LVTSusxYdCfF",
"""

print(response.text)
print(response)