import json
import sys

TS = "2026-10-14T132238Z"

payload = {
    "embeds": [
        {
            "title": "🧠 موجز الايسبورتس",
            "color": 6702322,
            "fields": [
                {
                    "name": "1. Team Liquid يوقّع شراكة جامعية مع Grand View University لأربع سنوات",
                    "value": (
                        "أعلنت جامعة Grand View (أيوا) عن مذكّرة تفاهم مدتها أربع سنوات مع Team Liquid "
                        "تشمل تطوير زيّ موحّد وقمصان مشتركة ومعسكرات صيفية بدءًا من 2027، وهو ما يعكس توجّه "
                        "الأندية الكبرى لاستثمار أطول أمدًا في القطاع الجامعي لاكتشاف المواهب وبناء الولاء "
                        "للعلامة التجارية بدل الاكتفاء بصفقات الاستحواذ الكبرى التي تباطأت هذا العام.\n"
                        "https://esports.gg/news/valorant/grand-view-team-liquid-esports-deal/"
                    ),
                },
                {
                    "name": "2. VALORANT Champions 2026 في شنغهاي: خروج الصين من بطولتها وهيمنة أمريكية نحو نهائي حصري",
                    "value": (
                        "فشلت JDG، الممثل الصيني الوحيد، في بلوغ ربع نهائي البطولة رغم استضافة الصين لها، بينما "
                        "تصدّرت فرق Americas (NRG وLOUD وG2 Esports) النصف الأعلى من القوسين، ما يفتح الباب أمام "
                        "نهائي كبير حصري بين LOUD وOptic-style أمريكية إذا خسرت Team Vitality الأوروبية نهائي "
                        "القوس العلوي أمام LOUD يوم 16 أكتوبر. النتيجة تُبرز تراجع تنافسية دوري LPL الصيني هذا الموسم.\n"
                        "https://www.strafe.com/news/read/americas-dominates-valorant-champions-2026-top-four-and-secures-grand-final-spot/"
                    ),
                },
                {
                    "name": "📈 اتجاه الفترة",
                    "value": (
                        "الصفقات الكبرى (استحواذ، تمويل) شبه غائبة هذه الفترة، في حين تتركّز حركة الأعمال في "
                        "شراكات أصغر وأطول أمدًا (جامعية، تجهيزات)، بالتوازي مع تحوّل ميزان القوة التنافسي في "
                        "VALORANT بوضوح نحو أمريكا الشمالية والجنوبية على حساب آسيا وأوروبا."
                    ),
                },
                {
                    "name": "🌐 نظرة خليجية",
                    "value": (
                        "لم تُرصد خلال هذه الفترة (8 ساعات) أخبار جديدة وموثّقة من منطقة الخليج تستحق الإبراز "
                        "بعيدًا عمّا غطّاه الموجز السابق (استحواذ Qiddiya على مشغّل Evo، وإعادة هيكلة Astralis)، "
                        "مع ترقّب تفاصيل أوضح حول Esports Nations Cup في الرياض نوفمبر المقبل."
                    ),
                },
            ],
            "footer": {"text": "2026-10-14 | 13:22 UTC"},
        }
    ]
}

with open(f"outbox/{TS}-analysis.json", "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)

print("wrote", f"outbox/{TS}-analysis.json")
