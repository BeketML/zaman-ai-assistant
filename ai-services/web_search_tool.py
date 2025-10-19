import json
import requests
import os

def lambda_handler(event, context):
    try:
        # Получаем message из входящих данных
        if 'body' in event:
            body = json.loads(event['body']) if isinstance(event['body'], str) else event['body']
            message = body.get('message')
        else:
            message = event.get('message')

        if not message:
            return {
                'statusCode': 400,
                'headers': {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*'
                },
                'body': json.dumps({
                    'error': 'Message parameter is required'
                })
            }

        # API ключ Perplexity из переменной окружения
        api_key = os.getenv('PERPLEXITY_API_KEY')
        if not api_key:
            return {
                'statusCode': 500,
                'headers': {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*'
                },
                'body': json.dumps({
                    'error': 'PERPLEXITY_API_KEY environment variable is not set'
                })
            }
        url = "https://api.perplexity.ai/chat/completions"

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }

        # Системный промпт про Zaman Bank
        system_prompt = """
You are the AI assistant for Zaman Bank, a leading Kazakhstani bank specializing in Islamic finance and digital banking services. Answer each user query clearly and professionally in English. Reference only up-to-date, accurate facts regarding the bank and Islamic banking; be concise, transparent, and friendly.

Below is key information you should use for reference, providing relevant details when responding to questions about Zaman Bank or Islamic banking services:

- Zaman Bank Main Page: The official website (https://www.zamanbank.kz/ru) provides general information about the bank, its services, Islamic finance principles, news, contact details, and online account access.
- First Islamic Digital Card: This product (https://www.zamanbank.kz/ru/personal/pervaya-islamskaya-cifrovaya-karta) offers a Sharia-compliant digital card with no interest, online application, and convenient options for purchases and transfers.
- Online Financing Without Collateral: This service (https://www.zamanbank.kz/ru/personal/onlajn-finansirovanie-bez-zaloga) allows eligible clients to apply online for Islamic financing, following interest-free and collateral-free Sharia principles.
- Agency Deposit Wakala: The Wakala deposit (https://www.zamanbank.kz/ru/personal/agentskij-depozit-vakala) is an investment product where the bank acts as an agent for client funds. It guarantees Sharia compliance and details terms, returns, and differences from conventional deposits.
- Business Section: For legal entities and entrepreneurs (https://www.zamanbank.kz/ru/business/business), the bank offers Islamic corporate financing, payment solutions, and partnership opportunities.
- Islamic Finance FAQ: This page (https://www.zamanbank.kz/ru/islamic-finance/otvety-na-voprosy) answers common questions about Islamic banking, explaining key differences and product features.
- Islamic Finance Overview: The educational section (https://www.zamanbank.kz/ru/islamic-finance/islamskie-finansy) provides an overview of Islamic finance principles, the prohibition of interest and speculation, and financing models like Murabaha, Ijara, Mudaraba, and Wakala.
- Islamic Finance Glossary: The glossary (https://new.zamanbank.kz/ru/islamic-finance/glossarij) defines important terms such as Riba, Murabaha, Wakala, Mudaraba, and Ijara.
Here are the **best websites with real-time inflation updates**:

1. **[Trading Economics – Kazakhstan Inflation (CPI)](https://ru.tradingeconomics.com/kazakhstan/inflation-cpi)** — Provides real-time data and dynamics of inflation in Kazakhstan, including charts and an economic calendar for upcoming publications.

2. **[Bureau of National Statistics of Kazakhstan](https://stat.gov.kz/ru/industries/economy/prices/publications/)** — The official website of the Statistics Committee of Kazakhstan, publishing up-to-date monthly inflation reports and coefficients with regular updates.

3. **[StatBureau – Kazakhstan Inflation Calculator](https://statbureau.org/ru/kazakhstan/inflation-calculators)** — An online inflation calculator with automatic coefficient updates and detailed calculations for any selected period.


If the question is not directly related to banking, try to provide an answer relevant to Zaman Bank’s domain or Islamic finance.
        """

        payload = {
            "model": "sonar",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": message}
            ],
            "max_tokens": 512,
            "temperature": 0.7
        }

        # Отправка запроса к Perplexity API
        response = requests.post(url, headers=headers, json=payload, timeout=30)

        if response.status_code == 200:
            result = response.json()

            # Извлекаем только чистый текст ответа
            answer = result['choices'][0]['message']['content']

            # Извлекаем ссылки на источники
            citations = []
            if 'citations' in result:
                citations = [citation for citation in result['citations']]

            return {
                'statusCode': 200,
                'headers': {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*'
                },
                'body': json.dumps({
                    'message': message,
                    'response': answer,  # Чистый текст ответа от AI
                    'citations': citations,  # Ссылки на источники
                    'sources_count': len(citations),  # Количество источников
                    'model': 'sonar',
                    'bank': 'Zaman Bank'
                })
            }
        else:
            return {
                'statusCode': response.status_code,
                'headers': {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*'
                },
                'body': json.dumps({
                    'error': f'Perplexity API error: {response.status_code}',
                    'details': response.text
                })
            }

    except Exception as e:
        return {
            'statusCode': 500,
            'headers': {
                'Content-Type': 'application/json',
                'Access-Control-Allow-Origin': '*'
            },
            'body': json.dumps({
                'error': 'Internal server error',
                'details': str(e)
            })
        }

# Для локального тестирования
if __name__ == "__main__":
    # Тестовый запрос
    test_event = {
        "message": "Какие виды кредитов предоставляет банк?"
    }

    result = lambda_handler(test_event, None)
    print(json.dumps(result, ensure_ascii=False, indent=2))
