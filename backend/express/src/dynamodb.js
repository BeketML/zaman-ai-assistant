const AWS = require('aws-sdk');
const config = require('./config.js');

AWS.config.update({
  accessKeyId: config.aws.accessKeyId,
  secretAccessKey: config.aws.secretAccessKey,
  region: config.aws.region
});

const dynamodb = new AWS.DynamoDB.DocumentClient();

class DynamoDBService {
  constructor() {
    this.tableName = config.dynamodb.userGoalsTableName;
  }

  // Create a new goal
  async createGoal(goalData) {
    const params = {
      TableName: this.tableName,
      Item: {
        goal_id: goalData.goal_id,
        user_id: goalData.user_id,
        timestamp: goalData.timestamp || Date.now(),
        goal_title: goalData.goal_title,
        goal_cost: goalData.goal_cost,
        goal_cost_collected: goalData.goal_cost_collected || 0,
        deadline: goalData.deadline,
        payment_period: goalData.payment_period || 'monthly',
        payment_period_cost: goalData.payment_period_cost,
        completed: goalData.completed || false,
        last_updated: goalData.last_updated || null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString()
      }
    };

    try {
      await dynamodb.put(params).promise();
      return { success: true, data: params.Item };
    } catch (error) {
      throw new Error(`Failed to create goal: ${error.message}`);
    }
  }

  // Get goal by goal_id using scan (since we need to find by goal_id only)
  async getGoal(goalId) {
    const params = {
      TableName: this.tableName,
      FilterExpression: 'goal_id = :goalId',
      ExpressionAttributeValues: {
        ':goalId': goalId
      }
    };

    try {
      const result = await dynamodb.scan(params).promise();
      return result.Items[0] || null;
    } catch (error) {
      throw new Error(`Failed to get goal: ${error.message}`);
    }
  }

  // Get goals by user_id using scan
  async getGoalsByUserId(userId, limit = 50) {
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
      
      // Sort by timestamp descending (newest first)
      const sortedItems = result.Items.sort((a, b) => (b.timestamp || 0) - (a.timestamp || 0));
      
      return sortedItems;
    } catch (error) {
      throw new Error(`Failed to get goals by user: ${error.message}`);
    }
  }

  // Update goal
  async updateGoal(goalId, updateData) {
    // First get the goal to verify it exists
    const goal = await this.getGoal(goalId);
    if (!goal) {
      throw new Error('Goal not found');
    }

    const updateExpression = [];
    const expressionAttributeNames = {};
    const expressionAttributeValues = {};

    // Build update expression dynamically
    Object.keys(updateData).forEach((key, index) => {
      if (key !== 'goal_id' && key !== 'timestamp') { // Don't allow updating goal_id or timestamp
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
        goal_id: goalId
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
      throw new Error(`Failed to update goal: ${error.message}`);
    }
  }

  // Delete goal
  async deleteGoal(goalId) {
    // First get the goal to verify it exists
    const goal = await this.getGoal(goalId);
    if (!goal) {
      throw new Error('Goal not found');
    }

    const params = {
      TableName: this.tableName,
      Key: {
        goal_id: goalId
      }
    };

    try {
      await dynamodb.delete(params).promise();
      return { success: true, message: 'Goal deleted successfully' };
    } catch (error) {
      throw new Error(`Failed to delete goal: ${error.message}`);
    }
  }

  // Get all goals (with pagination)
  async getAllGoals(limit = 50, lastEvaluatedKey = null) {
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
      throw new Error(`Failed to get all goals: ${error.message}`);
    }
  }

  // Topup goal - add amount to goal_cost_collected
  async topupGoal(goalId, amount) {
    // First get the goal to verify it exists
    const goal = await this.getGoal(goalId);
    if (!goal) {
      throw new Error('Goal not found');
    }

    const currentCollected = goal.goal_cost_collected || 0;
    const newCollected = currentCollected + amount;
    const targetAmount = goal.goal_cost || 0;
    
    // Check if goal is completed
    const isCompleted = newCollected >= targetAmount;

    // Try with just goal_id as the primary key
    const params = {
      TableName: this.tableName,
      Key: {
        goal_id: goalId
      },
      UpdateExpression: 'ADD goal_cost_collected :amount SET last_updated = :timestamp, updated_at = :updatedAt, completed = :completed',
      ExpressionAttributeValues: {
        ':amount': amount,
        ':timestamp': Date.now(),
        ':updatedAt': new Date().toISOString(),
        ':completed': isCompleted
      },
      ReturnValues: 'ALL_NEW'
    };

    try {
      const result = await dynamodb.update(params).promise();
      console.log(`Goal ${goalId} topup: +${amount}. Collected: ${newCollected}/${targetAmount}. Completed: ${isCompleted}`);
      return result.Attributes;
    } catch (error) {
      console.error('DynamoDB Update Error:', error);
      throw new Error(`Failed to topup goal: ${error.message}`);
    }
  }
}

module.exports = new DynamoDBService();
