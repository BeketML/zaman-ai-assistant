const AWS = require('aws-sdk');
const config = require('../config.js');

// Configure AWS
AWS.config.update({
  accessKeyId: config.aws.accessKeyId,
  secretAccessKey: config.aws.secretAccessKey,
  region: config.aws.region
});

const dynamodb = new AWS.DynamoDB.DocumentClient();

class PaymentsService {
  constructor() {
    this.tableName = config.dynamodb.userPaymentsTableName;
  }

  // Create a new payment
  async createPayment(paymentData) {
    const params = {
      TableName: this.tableName,
      Item: {
        required_payment_id: paymentData.required_payment_id,
        user_id: paymentData.user_id,
        payment_name: paymentData.payment_name,
        payment_cost: paymentData.payment_cost,
        payment_day: paymentData.payment_day,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString()
      }
    };

    try {
      await dynamodb.put(params).promise();
      return { success: true, data: params.Item };
    } catch (error) {
      throw new Error(`Failed to create payment: ${error.message}`);
    }
  }

  // Get payment by required_payment_id
  async getPayment(paymentId) {
    const params = {
      TableName: this.tableName,
      Key: {
        required_payment_id: paymentId
      }
    };

    try {
      const result = await dynamodb.get(params).promise();
      return result.Item;
    } catch (error) {
      throw new Error(`Failed to get payment: ${error.message}`);
    }
  }

  // Get payments by user_id using scan
  async getPaymentsByUserId(userId, limit = 50) {
    const params = {
      TableName: this.tableName,
      FilterExpression: 'user_id = :userId',
      ExpressionAttributeValues: {
        ':userId': userId
      },
      Limit: limit
    };

    try {
      const result = await dynamodb.scan(params).promise();
      
      // Sort by payment_day ascending (earliest payment first)
      const sortedItems = result.Items.sort((a, b) => parseInt(a.payment_day || 0) - parseInt(b.payment_day || 0));
      
      return sortedItems;
    } catch (error) {
      throw new Error(`Failed to get payments by user: ${error.message}`);
    }
  }

  // Update payment
  async updatePayment(paymentId, updateData) {
    const updateExpression = [];
    const expressionAttributeNames = {};
    const expressionAttributeValues = {};

    // Build update expression dynamically
    Object.keys(updateData).forEach((key, index) => {
      if (key !== 'required_payment_id') { // Don't allow updating required_payment_id
        updateExpression.push(`#${key} = :val${index}`);
        expressionAttributeNames[`#${key}`] = key;
        expressionAttributeValues[`:val${index}`] = updateData[key];
      }
    });

    updateExpression.push('#updated_at = :updatedAt');
    expressionAttributeNames['#updated_at'] = 'updated_at';
    expressionAttributeValues[':updatedAt'] = new Date().toISOString();

    const params = {
      TableName: this.tableName,
      Key: {
        required_payment_id: paymentId
      },
      UpdateExpression: `SET ${updateExpression.join(', ')}`,
      ExpressionAttributeNames: expressionAttributeNames,
      ExpressionAttributeValues: expressionAttributeValues,
      ReturnValues: 'ALL_NEW'
    };

    try {
      const result = await dynamodb.update(params).promise();
      return result.Attributes;
    } catch (error) {
      throw new Error(`Failed to update payment: ${error.message}`);
    }
  }

  // Delete payment
  async deletePayment(paymentId) {
    const params = {
      TableName: this.tableName,
      Key: {
        required_payment_id: paymentId
      }
    };

    try {
      await dynamodb.delete(params).promise();
      return { success: true, message: 'Payment deleted successfully' };
    } catch (error) {
      throw new Error(`Failed to delete payment: ${error.message}`);
    }
  }

  // Get all payments (with pagination)
  async getAllPayments(limit = 50, lastEvaluatedKey = null) {
    const params = {
      TableName: this.tableName,
      Limit: limit
    };

    if (lastEvaluatedKey) {
      params.ExclusiveStartKey = lastEvaluatedKey;
    }

    try {
      const result = await dynamodb.scan(params).promise();
      return {
        items: result.Items,
        lastEvaluatedKey: result.LastEvaluatedKey,
        count: result.Count
      };
    } catch (error) {
      throw new Error(`Failed to get all payments: ${error.message}`);
    }
  }

  // Get multiple payments by IDs
  async getPaymentsByIds(paymentIds) {
    const params = {
      RequestItems: {
        [this.tableName]: {
          Keys: paymentIds.map(id => ({ required_payment_id: id }))
        }
      }
    };

    try {
      const result = await dynamodb.batchGet(params).promise();
      return result.Responses[this.tableName] || [];
    } catch (error) {
      throw new Error(`Failed to get payments by IDs: ${error.message}`);
    }
  }

  // Process payment (mark as paid)
  async processPayment(paymentId) {
    const params = {
      TableName: this.tableName,
      Key: {
        required_payment_id: paymentId
      },
      UpdateExpression: 'SET paid = :paid, paid_at = :paidAt, updated_at = :updatedAt',
      ExpressionAttributeValues: {
        ':paid': true,
        ':paidAt': new Date().toISOString(),
        ':updatedAt': new Date().toISOString()
      },
      ReturnValues: 'ALL_NEW'
    };

    try {
      const result = await dynamodb.update(params).promise();
      return result.Attributes;
    } catch (error) {
      throw new Error(`Failed to process payment: ${error.message}`);
    }
  }
}

module.exports = new PaymentsService();
