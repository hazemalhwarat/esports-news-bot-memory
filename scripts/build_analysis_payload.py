import json

TS = "2026-10-18T051816Z"

payload = {
    "embeds": [
        {
            "title": "🧠 موجز الايسبورتس",
            "color": 6702322,
            "fields": [
                {
                    "name": '1. مؤتمر "Kingdom of Gaming" ينطلق في الرياض ديسمبر المقبل بدعم Savvy Games Group وUbisoft وRoblox',
                    "value": (
                        "يستهدف المؤتمر، الذي تنظّمه Tahaluf بالتعاون مع الاتحاد السعودي للأمن السيبراني "
                        "والبرمجة والدرونز، عقد نحو 25 صفقة استثمار ونشر بمشاركة أكثر من 200 مستثمر و300 "
                        "عارض وشركاء تأسيسيين مثل NEOM وأكاديمية تويق وAmazon Web Services، في خطوة تُحوّل "
                        "الرياض من مجرد مستضيف للبطولات إلى منصة مباشرة لصفقات صناعة الألعاب والاستثمار.\n"
                        "https://bridgemena.com/news/saudi-arabia-launches-kingdom-of-gaming-to-position-riyadh-as-a-global-hub-for-the-gaming-industry"
                    ),
                },
                {
                    "name": "2. تقرير Oxford Business Group: سوق الألعاب في دول الخليج يقفز إلى 5.1 مليار دولار في 2026 متجهاً نحو 9.3 مليار دولار بحلول 2031",
                    "value": (
                        "النمو المتسارع (من 4.6 مليار دولار في 2025) يعكس استمرار تدفّق رؤوس الأموال السيادية "
                        "الخليجية - خصوصاً من السعودية والإمارات - نحو الألعاب والرياضات الإلكترونية كجزء من "
                        "استراتيجيات التنويع الاقتصادي بعيداً عن النفط.\n"
                        "https://oxfordbusinessgroup.com/reports/qatar/2026-report/ict/in-the-game-the-gcc-is-exploring-e-sports-as-part-of-its-diversification-plans-analysis/"
                    ),
                },
                {
                    "name": "📈 اتجاه الفترة",
                    "value": (
                        "بينما تتجه الأضواء التنافسية هذه الساعات نحو حسم نهائيات VALORANT Champions شانغهاي "
                        "والمقعد الأخير في مرحلة السويسري ببطولة Worlds 2026، يبقى الزخم التجاري الحقيقي هذه "
                        "الفترة متركزًا في الخليج: مؤتمر استثماري جديد في الرياض وتقرير يرصد نموًا سنويًا "
                        "يقارب 11% في سوق الألعاب الخليجي - ما يؤكد تحوّل المنطقة من استضافة الفعاليات إلى "
                        "بناء بنية تحتية دائمة لرأس المال والصفقات في القطاع."
                    ),
                },
                {
                    "name": "🌐 نظرة خليجية",
                    "value": (
                        "أبرز أخبار هذه الفترة أصلاً خليجية المصدر (مؤتمر Kingdom of Gaming وتقرير نمو السوق "
                        "الخليجي أعلاه)، في غياب صفقات رعاية أو استحواذ جديدة ومؤكدة لفرق إقليمية مثل "
                        "Team Falcons أو Twisted Minds خلال الساعات الثماني الماضية."
                    ),
                },
            ],
            "footer": {"text": "2026-10-18 | 05:18 UTC"},
        }
    ]
}

with open(f"outbox/{TS}-analysis.json", "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)

print("wrote", f"outbox/{TS}-analysis.json")
