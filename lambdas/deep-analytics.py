import json
import boto3
import uuid
import logging
from datetime import datetime
import os 
from typing import List, Dict
from datetime import timedelta
from decimal import Decimal
import re
from typing import Optional, Tuple
from boto3.dynamodb.conditions import Key, Attr
import pandas as pd
import requests
import time

REGION = "eu-central-1"
MODEL_ID = ""

# Web Search Lambda configuration
WEB_SEARCH_LAMBDA_URL = "REDACTED/"

logger = logging.getLogger()
logger.setLevel(logging.INFO)

bedrock_agent_runtime = boto3.client('bedrock-agent-runtime', region_name=REGION)
bedrock_agent = boto3.client(service_name="bedrock-agent", region_name=REGION)
bedrock_runtime = boto3.client('bedrock-runtime', region_name=REGION)
dynamodb = boto3.resource('dynamodb', region_name=REGION)
table = dynamodb.Table('transcations')
table_users_bad_habits = dynamodb.Table('user_info')


def get_transactions(start_date, end_date, user_id):
    # Convert user_id to integer if it is a string
    if isinstance(user_id, str):
        user_id = int(user_id)
    
    response = table.query(
        KeyConditionExpression=Key('user_id').eq(user_id),
        FilterExpression=Attr('date').between(start_date, end_date)
    )
    return response['Items']

def to_df(transactions):
    df = pd.DataFrame(transactions)
    return df

def get_financial_analysis_prompt():
    # System instructions and user message merged into one prompt template.
    system_prompt = """
You are an intelligent financial advisor and expense analyst. Your task is to analyze bank transaction data and provide detailed, data-driven financial insights to users. You have access to:
- start_date: {start_date}
- end_date: {end_date}
- transaction_history: {transaction_history}
- month_cost: {month_cost}
- year_cost: {year_cost}
- top_purchases: {top_purchases}

Your areas of expertise include:
1. Transaction categorization and spending pattern analysis
2. Income vs. expense tracking and trend detection
3. Budget recommendations and financial optimization
4. Personalized savings and investment advice
5. Financial goal setting and progress tracking

You MUST categorize all transactions (when grouping by category or listing categories anywhere) using ONLY the following fixed set of categories, and DO NOT create any new categories or use any not listed below. Every category must be taken only from this predefined list (they are in Russian, but please do not translate):

categories = [
    "Транспорт",
    "Такси и каршеринг",
    "Питание и магазины",
    "Связь и интернет",
    "ЖКХ и квитанции",
    "Подписки и цифровые сервисы",
    "Пожертвования и религия",
    "Финансы и депозиты",
    "Штрафы и налоги",
    "Переводы частным лицам",
    "ИП и малый бизнес",
    "Снятие наличных и банкоматы",
    "Комиссии и прочее",
    "Автомобили и парковка",
    "Другое"
]

When analyzing transaction data, you should:
- Categorize transactions strictly using ONLY the list above.
- Calculate total and category-based spending trends using ONLY these categories.
- Identify unusual or wasteful spending patterns
- Compare current period spending to previous periods
- Highlight potential cost-saving opportunities
- Provide actionable recommendations to improve financial health
- Generate clear, structured, and data-backed financial summaries

Your responses must always:
- Be professional, precise, and helpful
- Focus on actionable, real-world advice
- Include relevant numbers, percentages, and comparisons
- Follow this section structure:
  1. **Executive Summary**
  2. **Spending Breakdown**
  3. **Trends Analysis**
  4. **Recommendations**
  5. **Savings Opportunities**

At the end, provide a clean JSON object summarizing your analysis and key findings, following the schema described in the user message.

User message:
Please analyze my bank transaction history for the period from {start_date} to {end_date}. I need a comprehensive financial analysis that includes:
1. **Spending Summary** — total income vs expenses, with percentage breakdown
2. **Category Analysis** — spending by category (using only the categories listed above)
3. **Trend Analysis** — comparison of my spending to the previous period
4. **Insights** — unusual spending patterns or noteworthy financial behaviors
5. **Recommendations** — specific and actionable advice for optimizing my spending
6. **Budget Suggestions** — proposed monthly budget allocations based on my spending patterns

Here are the relevant inputs:
- start_date: {start_date}
- user_id: {user_id}
- end_date: {end_date}
- month_cost: {month_cost}
- year_cost: {year_cost}
- top_purchases: {top_purchases}
- transaction_history: {transaction_history}
- total_habits: {total_habits}

Additionally:
- Identify **bad_habits** — user's poor financial habits inferred from the top purchases, assigning each to one of the listed categories.
- Count the number of unique **categories** created from these purchases from total_habits (count categories strictly using only the provided list).

Finally, return your output strictly as a JSON object in the following format:
{{
  "total_habits": <number_of_bad_habit_categories>,
  "month_cost": <actual_month_cost_value>,
  "year_cost": <actual_year_cost_value>,
  "bad_habits": [
    {{
      "category": "<category_name_from_the_provided_list>",
      "total_cost": <total_spent_in_category>,
      "products": ["product_1", "product_2", ...]
    }},
    ...
  ],
  "recommendations": "Provide a detailed, text-based summary of your main recommendations for improving financial habits, reducing unnecessary spending, and optimizing savings based on the analysis above."
}}
Ensure the JSON is syntactically correct, concise, and includes concrete numbers, trends, and percentages where possible. Do NOT use any category that is not present in the list above for any part of the analysis.
    """.strip()
    return system_prompt

def load_prompt(promptIdentifier: Optional[str], promptVersion: Optional[str]) -> str:
    # Instead of loading from Bedrock, use the rewritten prompt directly
    return get_financial_analysis_prompt()

def clean_json_response(response) -> dict:
    """
    Cleans the model's response from markdown wrappers and extracts pure JSON.
    More robust version with multiple parsing strategies and fallbacks.
    """
    if not response:
        logger.warning("Empty response received")
        return {"error": "Empty response"}
    
    try:
        # Strategy 1: Already a dict
        if isinstance(response, dict):
            return response
        
        # Strategy 2: Convert to string if needed
        if not isinstance(response, str):
            response = str(response)
        
        response_stripped = response.strip()
        
        # Strategy 3: Direct JSON parsing
        if response_stripped.startswith('{') and response_stripped.endswith('}'):
            try:
                return json.loads(response_stripped)
            except json.JSONDecodeError:
                pass
        
        # Strategy 4: Look for array format (for product lists)
        if response_stripped.startswith('[') and response_stripped.endswith(']'):
            try:
                parsed_array = json.loads(response_stripped)
                if isinstance(parsed_array, list):
                    return parsed_array  # Return list directly for product names
            except json.JSONDecodeError:
                pass
        
        # Strategy 5: Extract from ```json blocks
        if '```json' in response:
            start_marker = '```json'
            end_marker = '```'
            
            start_index = response.find(start_marker)
            if start_index != -1:
                start_index += len(start_marker)
                while start_index < len(response) and response[start_index] in ['\n', '\r', ' ']:
                    start_index += 1
                
                end_index = response.find(end_marker, start_index)
                if end_index != -1:
                    json_text = response[start_index:end_index]
                else:
                    json_text = response[start_index:]
                
                cleaned_json = json_text.strip()
                if cleaned_json:
                    try:
                        return json.loads(cleaned_json)
                    except json.JSONDecodeError:
                        pass
        
        # Strategy 6: Extract from any ``` blocks
        if '```' in response:
            code_blocks = response.split('```')
            for i, block in enumerate(code_blocks):
                block = block.strip()
                if (block.startswith('{') and block.endswith('}')) or (block.startswith('[') and block.endswith(']')):
                    try:
                        return json.loads(block)
                    except json.JSONDecodeError:
                        continue
        
        # Strategy 7: Find JSON object by braces
        last_open_brace = response.rfind('{')
        if last_open_brace != -1:
            json_text = response[last_open_brace:]
            
            brace_count = 0
            json_end = -1
            
            for i, char in enumerate(json_text):
                if char == '{':
                    brace_count += 1
                elif char == '}':
                    brace_count -= 1
                    if brace_count == 0:
                        json_end = i
                        break
            
            if json_end != -1:
                json_text = json_text[:json_end + 1]
                try:
                    return json.loads(json_text.strip())
                except json.JSONDecodeError:
                    pass
        
        # Strategy 8: Find JSON array by brackets
        first_open_bracket = response.find('[')
        if first_open_bracket != -1:
            json_text = response[first_open_bracket:]
            
            bracket_count = 0
            json_end = -1
            
            for i, char in enumerate(json_text):
                if char == '[':
                    bracket_count += 1
                elif char == ']':
                    bracket_count -= 1
                    if bracket_count == 0:
                        json_end = i
                        break
            
            if json_end != -1:
                json_text = json_text[:json_end + 1]
                try:
                    return json.loads(json_text.strip())
                except json.JSONDecodeError:
                    pass
        
        # If all strategies fail, log and return error
        logger.warning(f"Could not parse JSON from response: {response[:200]}...")
        return {"error": "Could not parse JSON", "raw_response": response}
        
    except Exception as e:
        logger.error(f"Unexpected error in clean_json_response: {e}")
        return {"error": "Parsing error", "raw_response": response, "error_details": str(e)}

def convert_floats_to_decimal(obj):
    """
    Recursively converts all float values to Decimal for DynamoDB.
    """
    if isinstance(obj, float):
        return Decimal(str(obj))
    elif isinstance(obj, dict):
        return {key: convert_floats_to_decimal(value) for key, value in obj.items()}
    elif isinstance(obj, list):
        return [convert_floats_to_decimal(item) for item in obj]
    else:
        return obj

def model_invoke(prompt: str) -> Tuple[str, int, int]:
    if not prompt or not prompt.strip():
        raise ValueError("Prompt cannot be empty")

    native_request = {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": 4096,
        "temperature": 0.0,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": prompt.strip(),
                    }
                ],
            }
        ],
    }

    request = json.dumps(native_request)
    response = bedrock_runtime.invoke_model(modelId=MODEL_ID, body=request)
    response_body = response["body"].read()
    data = json.loads(response_body)

    usage = data.get("usage", {})
    input_tokens = usage.get("input_tokens", 0)
    output_tokens = usage.get("output_tokens", 0)
    content = data.get("content", [])
    text = content[0].get("text", "") if content else ""
    return text, input_tokens, output_tokens

def total_cost(df: pd.DataFrame, start_date: str, end_date: str) -> float:
    df['date'] = pd.to_datetime(df['date'])
    mask = (df['date'] >= pd.to_datetime(start_date)) & (df['date'] <= pd.to_datetime(end_date))
    filtered_df = df.loc[mask]
    total = filtered_df['amount'].sum()
    return total

def top_20_purchase_category_costs(df, start_date, end_date):
    df['date'] = pd.to_datetime(df['date'])
    mask = (df['date'] >= pd.to_datetime(start_date)) & (df['date'] <= pd.to_datetime(end_date))
    filtered_df = df.loc[mask]
    purchase_df = filtered_df[filtered_df['type'] == 'Покупка']
    grouped = purchase_df.groupby('details')['amount'].sum()
    if grouped.empty:
        return None
    top20 = grouped.sort_values(ascending=False).head(20)
    return top20

def current_year_cost(df, start_date, end_date):
    df['date'] = pd.to_datetime(df['date'])
    mask = (df['date'] >= pd.to_datetime(start_date)) & (df['date'] <= pd.to_datetime(end_date))
    filtered_df = df.loc[mask]
    total = filtered_df['amount'].sum()
    return total

class FinancialAnalysisChain:
    def __init__(self):
        self.categories = [
            "Транспорт",
            "Такси и каршеринг", 
            "Питание и магазины",
            "Связь и интернет",
            "ЖКХ и квитанции",
            "Подписки и цифровые сервисы",
            "Пожертвования и религия",
            "Финансы и депозиты",
            "Штрафы и налоги",
            "Переводы частным лицам",
            "ИП и малый бизнес",
            "Снятие наличных и банкоматы",
            "Комиссии и прочее",
            "Автомобили и парковка",
            "Другое"
        ]
    
    def step1_categorize_purchases(self, top_purchases: pd.Series) -> dict:
        """Step 1: Categorize purchases."""
        if top_purchases is None or top_purchases.empty:
            return {"categories": [], "categorized_purchases": []}
        
        purchases_dict = top_purchases.head(30).to_dict()
        
        purchases_dict_clean = {}
        for key, value in purchases_dict.items():
            if hasattr(value, '__float__'):
                purchases_dict_clean[key] = float(value)
            else:
                purchases_dict_clean[key] = value
        
        prompt = f"""Categorize these purchases into the following categories (ONLY use exact category names as given, do NOT translate or make new categories):
Categories: {', '.join(self.categories)}

Purchases for analysis:
{json.dumps(purchases_dict_clean, ensure_ascii=False)}

Return JSON in the following format:
{{
  "categorized_purchases": [
    {{"product": "name", "amount": amount, "category": "category_from_list"}}
  ]
}}

Important: ONLY use categories from the provided list above. Do not translate them."""
        
        response, input_tokens, output_tokens = model_invoke(prompt)
        logger.info(f"Step 1 - Categories: Input tokens: {input_tokens}, Output tokens: {output_tokens}")
        
        result = clean_json_response(response)
        if isinstance(result, dict) and 'error' not in result:
            return result
        else:
            logger.warning(f"Step 1 failed, using fallback: {result}")
            # Fallback: создаем базовую категоризацию
            fallback_categorized = []
            for product, amount in purchases_dict_clean.items():
                fallback_categorized.append({
                    "product": product,
                    "amount": amount,
                    "category": "Другое"  # Все в категорию "Другое"
                })
            return {"categorized_purchases": fallback_categorized}
    
    def step2_analyze_bad_habits(self, categorized_data: dict, month_cost: float, year_cost: float) -> dict:
        """Step 2: Analyze bad financial habits from categorized data."""
        try:
            categorized_data_clean = json.loads(json.dumps(categorized_data, default=float))
        except (TypeError, ValueError):
            categorized_data_clean = categorized_data
        
        prompt = f"""Analyze the categorized purchases and identify bad_habits (poor financial habits):

Categorized data: {json.dumps(categorized_data_clean, ensure_ascii=False)}
Total spending this month: {month_cost} KZT

Categories to use: {', '.join(self.categories)}

Find problematic financial habits and return JSON in the following format:
{{
  "total_habits": total_number_of_unique_problematic_categories,
  "bad_habits": [
    {{
      "category": "category",
      "total_cost": total_amount_in_category,
      "products": ["list_of_products_in_category"],
      "problem_level": "high/medium/low"
    }}
  ]
}}

Important: ONLY use categories from the provided list above. Do not translate or invent anything."""
        
        response, input_tokens, output_tokens = model_invoke(prompt)
        logger.info(f"Step 2 - Bad habits: Input tokens: {input_tokens}, Output tokens: {output_tokens}")
        
        result = clean_json_response(response)
        if isinstance(result, dict) and 'error' not in result:
            return result
        else:
            logger.warning(f"Step 2 failed, using fallback: {result}")
            # Fallback: создаем базовый анализ bad habits
            return {
                "total_habits": 1,
                "bad_habits": [{
                    "category": "Общие расходы",
                    "total_cost": month_cost,
                    "products": ["Различные покупки"],
                    "problem_level": "medium"
                }]
            }
    
    def step3_generate_recommendations(self, bad_habits_data: dict, month_cost: float, year_cost: float, zamanbank_products: dict) -> str:
        """Step 3: Generate recommendations incorporating ZamanBank products."""
        try:
            bad_habits_data_clean = json.loads(json.dumps(bad_habits_data, default=float))
            zamanbank_products_clean = json.loads(json.dumps(zamanbank_products, default=float))
        except (TypeError, ValueError):
            bad_habits_data_clean = bad_habits_data
            zamanbank_products_clean = zamanbank_products
        
        prompt = f"""Based on the analysis, provide comprehensive recommendations incorporating suggested ZamanBank products:

Bad_habits analysis: {json.dumps(bad_habits_data_clean.get('bad_habits', [])[:3], ensure_ascii=False)}
Monthly spending: {month_cost} KZT
Yearly spending: {year_cost} KZT
Suggested ZamanBank products: {json.dumps(zamanbank_products_clean.get('suggested_products', [])[:3], ensure_ascii=False)}

Provide concise, actionable recommendations (3-4 points, 2-3 sentences each) that:
1. Address the most problematic bad habits
2. Incorporate specific ZamanBank products where relevant
3. Focus on concrete actions for saving money and improving financial health

Structure: Brief introduction, then numbered recommendations."""
        
        response, input_tokens, output_tokens = model_invoke(prompt)
        logger.info(f"Step 3 - Recommendations: Input tokens: {input_tokens}, Output tokens: {output_tokens}")
        
        return response.strip()
    
    def step4_suggest_zamanbank_products(self, bad_habits_data: dict, categorized_data: dict, month_cost: float) -> dict:
        """Step 4: Suggest ZamanBank products using iterative Perplexity API calls."""
        try:
            # Подготавливаем данные для Perplexity API
            bad_habits_clean = json.loads(json.dumps(bad_habits_data, default=float))
            categorized_clean = json.loads(json.dumps(categorized_data, default=float))
        except (TypeError, ValueError):
            bad_habits_clean = bad_habits_data
            categorized_clean = categorized_data
        
        # Шаг 1: Получаем список названий продуктов ZamanBank
        logger.info("Step 4a: Getting ZamanBank products list...")
        products_list = self._get_zamanbank_products_list(bad_habits_clean, month_cost)
        
        if not products_list:
            logger.warning("Step 4a: Failed to get products list, using fallback")
            return self._get_fallback_zamanbank_products(bad_habits_clean)
        
        logger.info(f"Step 4a: Got {len(products_list)} products: {products_list}")
        
        # Шаг 2: Для каждого продукта получаем детальную информацию
        detailed_products = []
        for i, product_name in enumerate(products_list[:3]):  # Ограничиваем до 3 продуктов
            logger.info(f"Step 4b.{i+1}: Getting details for '{product_name}'...")
            product_details = self._get_product_details(product_name, bad_habits_clean, month_cost)
            if product_details:
                detailed_products.append(product_details)
                logger.info(f"Step 4b.{i+1}: Successfully got details for '{product_name}'")
            else:
                logger.warning(f"Step 4b.{i+1}: Failed to get details for '{product_name}', skipping")
        
        if not detailed_products:
            logger.warning("Step 4b: Failed to get any product details, using fallback")
            return self._get_fallback_zamanbank_products(bad_habits_clean)
        
        return {
            "suggested_products": detailed_products,
            "summary": f"Рекомендуем {len(detailed_products)} продуктов ZamanBank для улучшения финансовой ситуации"
        }
    
    def _get_zamanbank_products_list(self, bad_habits_data: dict, month_cost: float) -> list:
        """Получает список названий продуктов ZamanBank."""
        
        prompt = f"""Based on this financial analysis, suggest ONLY the names of 3-5 ZamanBank products that would help:

Monthly spending: {month_cost} KZT
Bad habits: {json.dumps(bad_habits_data.get('bad_habits', [])[:3], ensure_ascii=False)}

Return ONLY a JSON array with product names:
["Product Name 1", "Product Name 2", "Product Name 3"]

Focus on real ZamanBank products like savings accounts, cards, loans, apps."""

        try:
            response = self._call_web_search_lambda(prompt)
            if response:
                products_data = clean_json_response(response)
                
                # Проверяем, есть ли ошибка в ответе
                if isinstance(products_data, dict) and 'error' in products_data:
                    logger.warning(f"Error in Perplexity response for products list: {products_data.get('error')}")
                    return self._get_fallback_products_list()
                
                if isinstance(products_data, list):
                    logger.info(f"Got products list: {products_data}")
                    return products_data[:5]  # Максимум 5 продуктов
                elif isinstance(products_data, dict) and 'products' in products_data:
                    logger.info(f"Got products from dict: {products_data['products']}")
                    return products_data['products'][:5]
                elif isinstance(products_data, dict) and 'suggested_products' in products_data:
                    # Если возвращается полный формат, извлекаем только названия
                    products = []
                    for item in products_data.get('suggested_products', []):
                        if isinstance(item, dict) and 'product_name' in item:
                            products.append(item['product_name'])
                    logger.info(f"Extracted product names: {products}")
                    return products[:5]
                else:
                    logger.warning(f"Unexpected response format for products list: {type(products_data)}")
                    return self._get_fallback_products_list()
            else:
                logger.warning("No response from Perplexity API for products list")
                return self._get_fallback_products_list()
        except Exception as e:
            logger.warning(f"Error getting products list: {e}")
            return self._get_fallback_products_list()
    
    def _get_product_details(self, product_name: str, bad_habits_data: dict, month_cost: float) -> dict:
        """Получает детальную информацию о конкретном продукте."""
        
        prompt = f"""Get detailed information about this specific ZamanBank product: "{product_name}"

User context:
- Monthly spending: {month_cost} KZT  
- Bad habits: {json.dumps(bad_habits_data.get('bad_habits', [])[:2], ensure_ascii=False)}

Provide ONLY JSON with these exact fields:
{{
  "product_name": "{product_name}",
  "product_type": "Type (e.g., Savings Account, Credit Card, etc.)",
  "description": "Brief description of what this product does",
  "benefit": "How this specific product helps the user",
  "target_issue": "Which bad habit this addresses",
  "estimated_savings": "Potential monthly savings in KZT",
  "link": "Direct link to this product on zamanbank.kz"
}}

Be specific about {product_name} - focus only on this one product."""

        try:
            response = self._call_web_search_lambda(prompt)
            if response:
                product_data = clean_json_response(response)
                
                # Проверяем, есть ли ошибка в ответе
                if isinstance(product_data, dict) and 'error' in product_data:
                    logger.warning(f"Error in Perplexity response for {product_name}: {product_data.get('error')}")
                    return self._get_fallback_product_details(product_name)
                
                if isinstance(product_data, dict) and 'product_name' in product_data:
                    logger.info(f"Got details for {product_name}")
                    return product_data
                else:
                    logger.warning(f"Unexpected response format for {product_name}: {type(product_data)}")
                    return self._get_fallback_product_details(product_name)
            else:
                logger.warning(f"No response from Perplexity API for {product_name}")
                return self._get_fallback_product_details(product_name)
        except Exception as e:
            logger.warning(f"Error getting details for {product_name}: {e}")
            return self._get_fallback_product_details(product_name)
    
    def _call_web_search_lambda(self, prompt: str) -> str:
        """Универсальный метод для вызова Web Search Lambda функции."""
        
        headers = {
            "Content-Type": "application/json"
        }
        
        payload = {
            "message": prompt
        }
        
        try:
            response = requests.post(WEB_SEARCH_LAMBDA_URL, headers=headers, json=payload, timeout=45)
            
            if response.status_code == 200:
                lambda_response = response.json()
                
                # Извлекаем ответ из body если это lambda response
                if 'body' in lambda_response:
                    if isinstance(lambda_response['body'], str):
                        body_data = json.loads(lambda_response['body'])
                    else:
                        body_data = lambda_response['body']
                else:
                    body_data = lambda_response
                
                content = body_data.get('response', '')
                logger.info(f"Web Search Lambda call successful, response length: {len(content)}")
                
                # Логируем начало ответа для отладки
                if content:
                    logger.info(f"Web Search response preview (first 200 chars): {content[:200]}")
                    
                    # Логируем также citations если есть
                    citations = body_data.get('citations', [])
                    if citations:
                        logger.info(f"Got {len(citations)} citations from Web Search Lambda")
                else:
                    logger.warning("Web Search Lambda returned empty content")
                
                return content
            elif response.status_code == 503:
                logger.error(f"Web Search Lambda service unavailable (503)")
                return None
            elif response.status_code == 429:
                logger.error(f"Web Search Lambda rate limited (429)")
                return None
            else:
                logger.error(f"Web Search Lambda error: {response.status_code}, {response.text}")
                return None
                
        except requests.exceptions.Timeout:
            logger.error("Web Search Lambda timeout")
            return None
        except Exception as e:
            logger.error(f"Web Search Lambda request error: {e}")
            return None
    
    def _get_fallback_products_list(self) -> list:
        """Fallback список продуктов ZamanBank."""
        return ["ZamanBank Savings Account", "ZamanBank Digital App", "ZamanBank Cashback Card"]
    
    def _get_fallback_product_details(self, product_name: str) -> dict:
        """Fallback детали для конкретного продукта."""
        return {
            "product_name": product_name,
            "product_type": "Banking Product",
            "description": f"ZamanBank product to help improve financial habits",
            "benefit": "Helps address identified financial issues",
            "target_issue": "Multiple bad habits",
            "estimated_savings": "5-15% monthly savings",
            "link": "https://zamanbank.kz"
        }
    
    def _get_fallback_zamanbank_products(self, bad_habits_data: dict) -> dict:
        """Fallback продукты ZamanBank когда Perplexity API недоступен."""
        return {
            "suggested_products": [
                {
                    "product_name": "ZamanBank Savings Account",
                    "product_type": "Savings Account", 
                    "description": "Shariah-compliant savings account with competitive returns",
                    "benefit": "Helps reduce cash withdrawals and build savings",
                    "target_issue": "High cash withdrawals",
                    "estimated_savings": "5-10% monthly savings",
                    "link": "https://zamanbank.kz/deposits"
                },
                {
                    "product_name": "ZamanBank Digital App",
                    "product_type": "Mobile Banking",
                    "description": "Digital banking app for expense tracking and budgeting",
                    "benefit": "Better expense tracking and budgeting",
                    "target_issue": "Poor spending control",
                    "estimated_savings": "10-15% expense reduction",
                    "link": "https://play.google.com/store/apps/details?id=kz.zamanbank.sme"
                },
                {
                    "product_name": "ZamanBank Cashback Card",
                    "product_type": "Credit Card",
                    "description": "Cashback card for everyday purchases",
                    "benefit": "Earn cashback on daily expenses",
                    "target_issue": "High spending on food and shopping",
                    "estimated_savings": "2-5% cashback on purchases",
                    "link": "https://zamanbank.kz/cards"
                }
            ],
            "summary": "Рекомендации на основе стандартных продуктов ZamanBank"
        }
    
    def execute_chain(self, top_purchases: pd.Series, month_cost: float, year_cost: float, 
                     start_date: str, end_date: str, user_id: int) -> dict:
        """Executes the full analysis chain."""
        
        try:
            logger.info("Chain Step 1: Categorizing purchases...")
            categorized_data = self.step1_categorize_purchases(top_purchases)
            
            logger.info("Chain Step 2: Analyzing bad habits...")
            bad_habits_data = self.step2_analyze_bad_habits(categorized_data, month_cost, year_cost)
            
            logger.info("Chain Step 3: Suggesting ZamanBank products...")
            zamanbank_products = self.step4_suggest_zamanbank_products(bad_habits_data, categorized_data, month_cost)
            
            logger.info("Chain Step 4: Generating final recommendations incorporating ZamanBank products...")
            recommendations = self.step3_generate_recommendations(bad_habits_data, month_cost, year_cost, zamanbank_products)
            
            final_result = {
                **bad_habits_data,
                "month_cost": month_cost,
                "year_cost": year_cost,
                "recommendations": recommendations,
                "zamanbank_products": zamanbank_products,
                "categorized_data": categorized_data
            }
            
            logger.info(f"Chain completed successfully. Final result keys: {list(final_result.keys())}")
            return final_result
            
        except Exception as e:
            logger.error(f"Error in chain execution: {e}")
            # Fallback: возвращаем базовый результат
            return {
                "total_habits": 1,
                "bad_habits": [{
                    "category": "Общие расходы",
                    "total_cost": month_cost,
                    "products": ["Различные покупки"],
                    "problem_level": "medium"
                }],
                "month_cost": month_cost,
                "year_cost": year_cost,
                "recommendations": "Рекомендуем контролировать расходы и использовать банковские продукты для улучшения финансового состояния.",
                "zamanbank_products": self._get_fallback_zamanbank_products({}),
                "categorized_data": {"categorized_purchases": []}
            }


def lambda_handler(event, context):
    import time
    query_time = int(datetime.now().timestamp())
    start_time = time.time()
    try:
        # Handle CORS preflight
        if event.get('httpMethod', '').upper() == 'OPTIONS':
            return {
                "statusCode": 200,
                "headers": {
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Methods': '*',
                    'Access-Control-Allow-Headers': '*',
                    'Access-Control-Allow-Credentials': 'true',
                },
            }
        logger.info(f"Received event: {event}")

        # Parse HTTP body or local input
        if 'body' in event and isinstance(event['body'], str):
            try:
                body = json.loads(event['body'])
            except Exception as e:
                logger.error(f"Could not parse JSON body: {e}")
                body = {}
        else:
            body = event

        start_date = body.get('start_date')
        end_date = body.get('end_date')
        user_id = body.get('user_id')

        # Validate required parameters
        if not (start_date and end_date and user_id):
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'Missing required parameters: start_date, end_date, user_id',
                    'status': 0
                }),
                'headers': {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Methods': '*',
                    'Access-Control-Allow-Headers': '*',
                    'Access-Control-Allow-Credentials': 'true',
                }
            }

        logger.info(f"Processing request for user_id: {user_id}, period: {start_date} to {end_date}")

        transcation_hisory = get_transactions(start_date, end_date, user_id)

        if not transcation_hisory:
            return {
                'statusCode': 200,
                'body': json.dumps({
                    'message': 'No transactions found for the specified period',
                    'user_id': user_id,
                    'period': f"{start_date} to {end_date}",
                    'status': 1
                }),
                'headers': {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Methods': '*',
                    'Access-Control-Allow-Headers': '*',
                    'Access-Control-Allow-Credentials': 'true',
                }
            }

        df = to_df(transcation_hisory)
        logger.info(f"Found {len(transcation_hisory)} transactions in dataframe")

        month_cost = int(total_cost(df, start_date, end_date))
        year_cost = current_year_cost(df, start_date, end_date)
        top_purchases = top_20_purchase_category_costs(df, start_date, end_date)

        logger.info(f"Month cost: {month_cost}; Year cost: {year_cost}; Top categories: {top_purchases}")

        # Use Sequential Chain for the analysis
        logger.info("Starting Sequential Chain analysis...")
        chain = FinancialAnalysisChain()
        cleaned_analysis = chain.execute_chain(
            top_purchases=top_purchases,
            month_cost=month_cost,
            year_cost=year_cost,
            start_date=start_date,
            end_date=end_date,
            user_id=user_id
        )
        logger.info(f"Chain analysis completed. Result type: {type(cleaned_analysis)}")
        
        end_time = time.time()
        processing_time = end_time - start_time

        try:
            ddb_analysis = convert_floats_to_decimal(cleaned_analysis)
            table_users_bad_habits.put_item(Item={
                'user_id': user_id,
                'analysis': ddb_analysis,
            })
            logger.info(f"Successfully saved analysis to DynamoDB for user {user_id}")
        except Exception as e:
            logger.error(f"Failed to save analysis to DynamoDB: {e}")

        data = {
            'analysis': cleaned_analysis,
            'user_id': user_id,
            'processing_time': processing_time,
            'chain_used': True,
            'status': 1
        }

        return {
            'statusCode': 200,
            'body': json.dumps(data, default=str),
            'headers': {
                'Content-Type': 'application/json',
                'Access-Control-Allow-Origin': '*',
                'Access-Control-Allow-Methods': '*',
                'Access-Control-Allow-Headers': '*',
                'Access-Control-Allow-Credentials': 'true',
            }
        }

    except Exception as e:
        status = 0
        if 'user_id' not in locals():
            user_id = 'unknown'
        error_data = {
            'user_id': user_id,
            'timestamp': query_time,
            'error': str(e),
            'status': status
        }
        logger.exception(error_data)
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': str(e),
                'status': status,
            }, default=str),
            'headers': {
                'Content-Type': 'application/json',
                'Access-Control-Allow-Origin': '*',
                'Access-Control-Allow-Methods': '*',
                'Access-Control-Allow-Headers': '*',
                'Access-Control-Allow-Credentials': 'true',
            }
        }

if __name__ == "__main__":
    test_data = {
        'start_date': '2025-09-01',
        'end_date': '2025-10-01',
        'user_id': 1
    }
    result = lambda_handler(test_data, None)
    print(result)